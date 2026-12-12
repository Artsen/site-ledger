import asyncio
import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawler.public_assessment_scope import exclusion
from app.crawler.resource_classification import classify_response
from app.crawler.robots_policy import RobotsDecision, RobotsPolicy
from app.crawler.safe_fetch import (
    FetchLimits,
    RedirectFailureError,
    ResponseTooLargeError,
    SafeHttpFetcher,
    TotalRequestTimeoutError,
    connect_error_type,
)
from app.crawler.scope import ScopeConfig, ScopeEngine
from app.crawler.secure_transport import PinnedAsyncHTTPTransport
from app.crawler.security import (
    DestinationResolutionError,
    UnsafeDestinationError,
    validate_public_destination,
)
from app.crawler.url_normalizer import NormalizedUrl
from app.models import (
    ResourceOccurrence,
    ResourceReferenceOccurrence,
    ResourceSnapshot,
    Scan,
    ScanSeed,
    StaticFetchAttempt,
    WebResource,
)
from app.services.cache_policy import (
    find_revalidation_candidate,
    representation_headers,
    request_variant_fingerprint,
    response_header_value,
)
from app.services.parse_artifacts import get_or_create_artifact
from app.services.repositories import get_or_create_resource
from app.services.site_pages import ensure_site_page
from app.services.structured_content import get_or_create_structured_artifact
from app.storage.content_store import LocalContentStore

TRANSIENT_FETCH_ERRORS = {
    "request_timeout",
    "connection_timeout",
    "read_timeout",
    "connection_error",
    "connection_reset",
    "dns_error",
    "transient_tls_disconnect",
}
TEMPORARY_HTTP_STATUSES = {408, 425, 429, 502, 503, 504}
BOUNDED_ERROR_MESSAGE_LENGTH = 8000


class _CrawlCancelled(Exception):
    """Cancellation at a robots lookup checkpoint, before the next Page request."""


@dataclass(frozen=True)
class CrawlItem:
    normalized: NormalizedUrl
    requested_url: str
    depth: int
    policy_key: str


@dataclass(frozen=True)
class RetryWork:
    item: CrawlItem
    snapshot_id: int
    attempt_number: int
    retry_reason: str
    delay_ms: int


@dataclass(frozen=True)
class RetryDecision:
    retryable: bool
    reason: str | None = None
    retry_after_ms: int | None = None


@dataclass(frozen=True)
class StaticCrawlResult:
    had_errors: bool
    cancelled: bool
    stop_reason: str
    fatal_error: str | None = None


class StaticPageCrawler:
    def __init__(
        self,
        db: Session,
        store: LocalContentStore,
        transport: httpx.AsyncBaseTransport | None = None,
        should_cancel: Callable[[], bool] | None = None,
        progress_callback: Callable[[Scan], None] | None = None,
        retry_progress_callback: Callable[[int, int], None] | None = None,
        fence_domain_mutation: Callable[[Session], None] | None = None,
    ):
        self.db = db
        self.store = store
        self.transport = transport
        self.should_cancel = should_cancel
        self.progress_callback = progress_callback
        self.retry_progress_callback = retry_progress_callback
        self.fence_domain_mutation = fence_domain_mutation
        self._resource_cache: dict[str, WebResource] = {}
        self._discovered_resource_ids: set[int] = set()
        self._resource_reference_occurrence_count = 0
        self._normalization_version = "url-normalization-v1"
        self._robots: RobotsPolicy | None = None

    async def run(self, scan: Scan) -> None:
        await self._execute(scan, finalize=True)

    async def collect(self, scan: Scan) -> StaticCrawlResult:
        return await self._execute(scan, finalize=False)

    async def _execute(self, scan: Scan, *, finalize: bool) -> StaticCrawlResult:
        self._resource_cache.clear()
        self._discovered_resource_ids.clear()
        self._resource_reference_occurrence_count = 0
        self._normalization_version = scan.url_normalization_version
        config = ScopeConfig.from_dict(scan.scope_config)
        self._robots = RobotsPolicy(
            config,
            transport=self.transport,
            checkpoint=self._raise_if_cancelled,
            after_fetch=lambda: self._sleep_with_cancellation(
                config.delay_between_requests_ms / 1000, scan
            ),
        )
        scope = ScopeEngine(config, scan.starting_url, scan.url_normalization_version)
        initial = scope.evaluate(scan.starting_url)
        if initial.normalized is None or not initial.in_scope:
            message = initial.exclusion_reason or "Starting URL is out of scope"
            if finalize:
                scan.status = "failed"
                scan.fatal_error_message = message
                scan.finished_at = datetime.now(UTC)
            self._commit()
            return StaticCrawlResult(False, False, "invalid_starting_url", message)

        if finalize:
            scan.status = "running"
            scan.started_at = datetime.now(UTC)
        queue = self._initial_queue(scan, initial.normalized, scope)
        retry_queue: deque[RetryWork] = deque()
        seen = {item.policy_key for item in queue}
        fetched: set[str] = set()
        had_errors = False
        self._update_counts(scan, len(seen), len(fetched), len(queue))
        self._commit()

        connection_limits = httpx.Limits(
            max_connections=config.concurrent_requests_per_host,
            max_keepalive_connections=config.concurrent_requests_per_host,
        )
        client = httpx.AsyncClient(
            follow_redirects=False,
            max_redirects=config.max_redirects,
            timeout=config.request_timeout_seconds,
            transport=self.transport
            or PinnedAsyncHTTPTransport(
                allow_private_networks=config.allow_private_networks,
                limits=connection_limits,
            ),
            limits=connection_limits,
            trust_env=False,
        )

        try:
            while (
                (queue or retry_queue)
                and scan.status != "cancelled"
                and len(fetched) < config.max_pages
            ):
                if self._cancel_requested():
                    scan.status = "cancelled"
                    break
                retry_work = retry_queue.popleft() if not queue else None
                item = retry_work.item if retry_work else queue.popleft()
                attempt_number = retry_work.attempt_number if retry_work else 1
                scan.queued_count = len(queue) + len(retry_queue)
                self._commit()
                if item.depth > config.max_depth:
                    scan.skipped_count += 1
                    continue
                if retry_work and retry_work.delay_ms:
                    await self._sleep_with_cancellation(retry_work.delay_ms / 1000, scan)
                    if scan.status == "cancelled":
                        break

                started_at = datetime.now(UTC)
                try:
                    attempt_snapshot, anchors, resource_references = await self._fetch_one(
                        scan, item, config, scope, client
                    )
                except _CrawlCancelled:
                    scan.status = "cancelled"
                    break
                finished_at = datetime.now(UTC)
                decision = _retry_decision(attempt_snapshot, config)
                canonical = attempt_snapshot
                if retry_work:
                    existing = self.db.get(ResourceSnapshot, retry_work.snapshot_id)
                    if existing is None:
                        raise RuntimeError("Static retry snapshot disappeared")
                    self._replace_snapshot_outcome(scan, existing, attempt_snapshot)
                    canonical = existing
                if attempt_snapshot.retrieval_method != "robots_policy_not_requested":
                    self._record_attempt(
                        scan,
                        canonical,
                        attempt_snapshot,
                        attempt_number,
                        started_at,
                        finished_at,
                        decision,
                    )
                if retry_work:
                    self.db.delete(attempt_snapshot)

                if decision.retryable and attempt_number < config.static_max_attempts:
                    retry_queue.append(
                        RetryWork(
                            item=item,
                            snapshot_id=canonical.id,
                            attempt_number=attempt_number + 1,
                            retry_reason=decision.reason or "transient_failure",
                            delay_ms=_retry_delay_ms(config, attempt_number, decision),
                        )
                    )
                    self._mark_seed(scan.id, item.normalized.normalized_url, "queued")
                else:
                    fetched.add(item.policy_key)
                    if decision.retryable:
                        scan.static_retry_exhausted_count += 1
                    if canonical.error_type:
                        had_errors = True
                        self._mark_seed(scan.id, item.normalized.normalized_url, "failed")
                    else:
                        if attempt_number > 1:
                            scan.static_recovered_after_retry_count += 1
                        self._mark_seed(scan.id, item.normalized.normalized_url, "fetched")
                        self._persist_anchors(
                            scan,
                            canonical,
                            item,
                            anchors,
                            config,
                            scope,
                            seen,
                            queue,
                            discover=True,
                        )
                        self._persist_resource_references(
                            canonical,
                            item,
                            resource_references,
                            scope,
                        )
                        if canonical.representation_kind == "html_page":
                            scan.html_page_observed_count += 1
                        elif canonical.representation_kind not in {None, "unknown"}:
                            scan.resource_observed_count += 1
                            self._discovered_resource_ids.add(canonical.resource_id)
                        scan.resource_discovered_count = len(self._discovered_resource_ids)
                        scan.resource_reference_occurrence_count = (
                            self._resource_reference_occurrence_count
                        )

                self._update_counts(scan, len(seen), len(fetched), len(queue) + len(retry_queue))
                self._commit()
                if retry_work and self.retry_progress_callback:
                    self.retry_progress_callback(
                        scan.static_retry_request_count,
                        scan.static_retry_request_count + len(retry_queue),
                    )
                else:
                    self._progress(scan)
                if config.delay_between_requests_ms:
                    await self._sleep_with_cancellation(
                        config.delay_between_requests_ms / 1000, scan
                    )
        finally:
            await client.aclose()

        cancelled = scan.status == "cancelled"
        stop_reason = (
            "cancelled_by_user"
            if cancelled
            else ("page_limit_reached" if queue or retry_queue else "queue_exhausted")
        )
        if finalize:
            scan.stop_reason = stop_reason
            if not cancelled:
                scan.status = "completed_with_errors" if had_errors else "completed"
            scan.finished_at = datetime.now(UTC)
        scan.queued_count = len(queue) + len(retry_queue)
        self._commit()
        self._progress(scan)
        return StaticCrawlResult(had_errors, cancelled, stop_reason)

    async def _fetch_one(
        self,
        scan: Scan,
        item: CrawlItem,
        config: ScopeConfig,
        scope: ScopeEngine,
        client: httpx.AsyncClient | None,
    ) -> tuple[ResourceSnapshot, list[Any], list[Any]]:
        try:
            if config.public_assessment_policy is not None:
                denied = exclusion(item.requested_url, policy=config.public_assessment_policy)
                if denied:
                    return self._record_failure(scan, item, "scope_excluded", denied), [], []
            if self._robots is not None:
                robots = await self._robots.check(item.requested_url)
                if not robots.allowed:
                    return self._record_robots_block(scan, item, robots), [], []
            resource = self._resource(item.normalized)
            request_headers = representation_headers(config.user_agent)
            fingerprint = request_variant_fingerprint(request_headers)
            candidate = (
                find_revalidation_candidate(
                    self.db,
                    scan=scan,
                    resource_id=resource.id,
                    request_headers=request_headers,
                    store=self.store,
                )
                if config.enable_http_revalidation
                else None
            )
            fetch_headers = {"Accept": request_headers["accept"]}
            if candidate is not None:
                fetch_headers.update(candidate.request_headers)
            fetcher = SafeHttpFetcher(
                FetchLimits(
                    timeout_seconds=config.request_timeout_seconds,
                    max_response_bytes=config.max_html_response_bytes,
                    max_redirects=config.max_redirects,
                    user_agent=config.user_agent,
                    allow_private_networks=config.allow_private_networks,
                    metadata_only_non_html=True,
                    public_assessment_policy=config.public_assessment_policy,
                ),
                transport=self.transport,
                redirect_validator=lambda url: self._validate_page_redirect(scope, url),
                destination_validator=validate_public_destination,
                client=client,
                connection_pinning=self.transport is None,
            )
            result = await fetcher.get(item.requested_url, headers=fetch_headers)
            if candidate is not None:
                scan.conditional_request_count += 1
            if candidate is not None and result.http_status == 304:
                if result.final_url == candidate.snapshot.final_url and candidate.snapshot.blob:
                    revalidation_artifact_result = get_or_create_artifact(
                        self.db,
                        blob=candidate.snapshot.blob,
                        store=self.store,
                        resolution_base_url=candidate.snapshot.final_url
                        or candidate.snapshot.requested_url,
                    )
                    get_or_create_structured_artifact(
                        self.db,
                        candidate.snapshot.blob,
                        store=self.store,
                    )
                    revalidation_artifact = revalidation_artifact_result.artifact
                    anchors = revalidation_artifact_result.anchors
                    resource_references = revalidation_artifact_result.resource_references
                    snapshot = ResourceSnapshot(
                        scan_id=scan.id,
                        resource_id=resource.id,
                        requested_url=item.requested_url,
                        final_url=candidate.snapshot.final_url,
                        http_status=candidate.snapshot.http_status,
                        content_type=candidate.snapshot.content_type,
                        encoding=candidate.snapshot.encoding,
                        crawl_depth=item.depth,
                        fetched_at=datetime.now(UTC),
                        response_time_ms=result.response_time_ms,
                        response_headers=candidate.snapshot.response_headers,
                        redirect_chain=result.redirect_chain,
                        html_blob_id=candidate.snapshot.html_blob_id,
                        parse_artifact_id=revalidation_artifact.id,
                        reused_from_snapshot_id=candidate.snapshot.id,
                        raw_html_sha256=candidate.snapshot.raw_html_sha256,
                        head_sha256=revalidation_artifact.head_sha256,
                        page_title=revalidation_artifact.page_title,
                        html_language=revalidation_artifact.html_language,
                        meta_description=revalidation_artifact.meta_description,
                        meta_robots=revalidation_artifact.meta_robots,
                        canonical_url=revalidation_artifact.canonical_url,
                        parsed_head_json=revalidation_artifact.parsed_head_json,
                        fetch_state="fetched",
                        error_type=None,
                        error_message=None,
                        retrieval_method="conditional_not_modified",
                        parse_method="reused_not_modified",
                        retrieval_http_status=304,
                        retrieval_response_headers=result.headers,
                        network_bytes_transferred=0,
                        request_variant_fingerprint=candidate.fingerprint,
                        etag=candidate.snapshot.etag,
                        last_modified=candidate.snapshot.last_modified,
                        cache_control=candidate.snapshot.cache_control,
                        vary_header=candidate.snapshot.vary_header,
                        representation_kind="html_page",
                        representation_rule=candidate.snapshot.representation_rule
                        or "mime_text_html",
                        normalized_mime_type=candidate.snapshot.normalized_mime_type,
                        file_extension=candidate.snapshot.file_extension,
                        content_disposition_filename=(
                            candidate.snapshot.content_disposition_filename
                        ),
                        declared_content_length=candidate.snapshot.declared_content_length,
                        response_body_state="not_available",
                        inspected_prefix_byte_count=0,
                    )
                    self.db.add(snapshot)
                    self.db.flush()
                    ensure_site_page(
                        self.db,
                        scan=scan,
                        resource=resource,
                        associated_at=snapshot.fetched_at,
                    )
                    scan.not_modified_count += 1
                    scan.parse_reuse_count += 1
                    scan.reused_content_bytes += candidate.snapshot.blob.raw_byte_size
                    return snapshot, anchors, resource_references
                result = await fetcher.get(
                    item.requested_url,
                    headers={"Accept": request_headers["accept"]},
                )
            content_type = result.content_type
            classification = classify_response(
                url=result.final_url,
                content_type=content_type,
                content_disposition=result.headers.get("content-disposition"),
                prefix=result.content[:4096],
            )
            is_html = classification.is_html
            blob = (
                self.store.put_html(self.db, result.content, content_type, result.encoding)
                if is_html
                else None
            )
            artifact_result = (
                get_or_create_artifact(
                    self.db,
                    blob=blob,
                    content=result.content,
                    resolution_base_url=result.final_url,
                    force_parse=not config.enable_parse_reuse,
                )
                if blob
                else None
            )
            if blob is not None:
                get_or_create_structured_artifact(
                    self.db,
                    blob,
                    content=result.content,
                )
            artifact = artifact_result.artifact if artifact_result else None
            anchors = artifact_result.anchors if artifact_result else []
            resource_references = artifact_result.resource_references if artifact_result else []
            if artifact_result:
                if artifact_result.parsed:
                    scan.full_parse_count += 1
                else:
                    scan.parse_reuse_count += 1
            scan.network_bytes_transferred += result.network_bytes_transferred
            snapshot = ResourceSnapshot(
                scan_id=scan.id,
                resource_id=resource.id,
                requested_url=item.requested_url,
                final_url=result.final_url,
                http_status=result.http_status,
                content_type=content_type,
                encoding=result.encoding,
                crawl_depth=item.depth,
                fetched_at=datetime.now(UTC),
                response_time_ms=result.response_time_ms,
                response_headers=result.headers,
                redirect_chain=result.redirect_chain,
                html_blob_id=blob.id if blob else None,
                parse_artifact_id=artifact.id if artifact else None,
                raw_html_sha256=blob.sha256 if blob else None,
                head_sha256=artifact.head_sha256 if artifact else None,
                page_title=artifact.page_title if artifact else None,
                html_language=artifact.html_language if artifact else None,
                meta_description=artifact.meta_description if artifact else None,
                meta_robots=artifact.meta_robots if artifact else None,
                canonical_url=artifact.canonical_url if artifact else None,
                parsed_head_json=artifact.parsed_head_json if artifact else None,
                fetch_state="fetched",
                error_type=None,
                error_message=None,
                retrieval_method="full_fetch_after_revalidation_fallback"
                if candidate is not None
                else "full_fetch"
                if is_html
                else "non_html",
                parse_method=artifact_result.parse_method if artifact_result else "not_applicable",
                retrieval_http_status=result.http_status,
                retrieval_response_headers=result.headers,
                network_bytes_transferred=result.network_bytes_transferred,
                request_variant_fingerprint=fingerprint,
                etag=response_header_value(result.headers, "etag"),
                last_modified=response_header_value(result.headers, "last-modified"),
                cache_control=response_header_value(result.headers, "cache-control"),
                vary_header=response_header_value(result.headers, "vary"),
                representation_kind=classification.kind,
                representation_rule=classification.rule,
                normalized_mime_type=classification.normalized_mime_type,
                file_extension=classification.file_extension,
                content_disposition_filename=classification.content_disposition_filename,
                declared_content_length=_content_length(result.headers),
                response_body_state=result.response_body_state,
                inspected_prefix_byte_count=result.inspected_prefix_byte_count,
            )
            self.db.add(snapshot)
            self.db.flush()
            if is_html:
                ensure_site_page(
                    self.db,
                    scan=scan,
                    resource=resource,
                    associated_at=snapshot.fetched_at,
                )
            return snapshot, anchors, resource_references
        except httpx.TooManyRedirects as exc:
            return self._record_failure(scan, item, "too_many_redirects", str(exc)), [], []
        except ResponseTooLargeError as exc:
            return (
                self._record_failure(
                    scan, item, "response_too_large", str(exc), redirect_chain=exc.redirect_chain
                ),
                [],
                [],
            )
        except RedirectFailureError as exc:
            return (
                self._record_failure(
                    scan,
                    item,
                    exc.error_type,
                    str(exc),
                    final_url=exc.final_url,
                    http_status=exc.http_status,
                    response_headers=exc.response_headers,
                    redirect_chain=exc.redirect_chain,
                ),
                [],
                [],
            )
        except TotalRequestTimeoutError as exc:
            return self._record_failure(scan, item, "request_timeout", str(exc)), [], []
        except httpx.ConnectTimeout as exc:
            return self._record_failure(scan, item, "connection_timeout", str(exc)), [], []
        except httpx.ReadTimeout as exc:
            return self._record_failure(scan, item, "read_timeout", str(exc)), [], []
        except httpx.ConnectError as exc:
            return self._record_failure(scan, item, connect_error_type(exc), str(exc)), [], []
        except (httpx.ReadError, httpx.RemoteProtocolError) as exc:
            return self._record_failure(scan, item, connect_error_type(exc), str(exc)), [], []
        except DestinationResolutionError as exc:
            return self._record_failure(scan, item, "dns_error", str(exc)), [], []
        except UnsafeDestinationError as exc:
            return self._record_failure(scan, item, "unsafe_destination", str(exc)), [], []
        except httpx.InvalidURL as exc:
            return self._record_failure(scan, item, "invalid_url", str(exc)), [], []
        except ValueError as exc:
            return self._record_failure(scan, item, "invalid_url", str(exc)), [], []

    async def _validate_page_redirect(
        self, scope: ScopeEngine, url: str
    ) -> tuple[bool, str | None, str | None, str | None]:
        result = await _validate_redirect(scope, url)
        if not result[0] or self._robots is None:
            return result
        robots = await self._robots.check(result[3] or url)
        if not robots.allowed:
            return False, robots.error_type, robots.message, result[3]
        return result

    def _record_robots_block(
        self, scan: Scan, item: CrawlItem, decision: RobotsDecision
    ) -> ResourceSnapshot:
        snapshot = self._record_failure(
            scan, item, decision.error_type or "robots_unavailable", decision.message or ""
        )
        # A policy outcome is not a fetched Page or a failed HTTP attempt. Keep the
        # collection diagnostic without copying robots HTTP status/body onto the Page.
        snapshot.retrieval_method = "robots_policy_not_requested"
        snapshot.parse_method = "not_applicable"
        snapshot.response_body_state = "not_available"
        snapshot.network_bytes_transferred = 0
        return snapshot

    def _persist_anchors(
        self,
        scan: Scan,
        snapshot: ResourceSnapshot,
        item: CrawlItem,
        anchors: list[Any],
        config: ScopeConfig,
        scope: ScopeEngine,
        seen: set[str],
        queue: deque[CrawlItem],
        *,
        discover: bool,
    ) -> None:
        for anchor in anchors:
            result = scope.evaluate(
                anchor.raw_href or "", snapshot.final_url or item.requested_url, seen
            )
            target = self._resource(result.normalized) if result.normalized else None
            inferred = classify_response(
                url=result.normalized.normalized_url if result.normalized else anchor.resolved_url,
                content_type=None,
            )
            self.db.add(
                ResourceOccurrence(
                    source_snapshot_id=snapshot.id,
                    raw_href=anchor.raw_href,
                    resolved_url=anchor.resolved_url,
                    normalized_target_url=(
                        result.normalized.normalized_url if result.normalized else None
                    ),
                    target_resource_id=target.id if target else None,
                    anchor_text=anchor.anchor_text,
                    title=anchor.title,
                    aria_label=anchor.aria_label,
                    rel=anchor.rel,
                    target=anchor.target,
                    dom_path=anchor.dom_path,
                    in_scope=result.in_scope,
                    scope_decision=result.decision,
                    exclusion_reason=result.exclusion_reason,
                    link_role=anchor.link_role,
                    link_role_rule=anchor.link_role_rule,
                    link_context_json=anchor.link_context_json,
                )
            )
            if target is not None and inferred.kind not in {"html_page", "unknown", "other"}:
                self._discovered_resource_ids.add(target.id)
                self._resource_reference_occurrence_count += 1
            if (
                discover
                and result.in_scope
                and result.normalized is not None
                and result.site_policy_key not in seen
                and item.depth + 1 <= config.max_depth
                and len(seen) < config.max_pages
            ):
                policy_key = result.site_policy_key or result.normalized.normalized_url
                seen.add(policy_key)
                queue.append(
                    CrawlItem(
                        result.normalized,
                        result.normalized.normalized_url,
                        item.depth + 1,
                        policy_key,
                    )
                )

    def _persist_resource_references(
        self,
        snapshot: ResourceSnapshot,
        item: CrawlItem,
        references: list[Any],
        scope: ScopeEngine,
    ) -> None:
        for reference in references:
            result = scope.evaluate(
                reference.raw_url,
                snapshot.final_url or item.requested_url,
            )
            if result.normalized is None:
                continue
            target = self._resource(result.normalized)
            self.db.add(
                ResourceReferenceOccurrence(
                    source_snapshot_id=snapshot.id,
                    target_resource_id=target.id,
                    relation_type=reference.relation_type,
                    element_tag=reference.element_tag,
                    attribute_name=reference.attribute_name,
                    raw_url=reference.raw_url,
                    resolved_url=reference.resolved_url,
                    normalized_target_url=result.normalized.normalized_url,
                    inferred_kind=reference.inferred_kind,
                    classification_rule=reference.classification_rule,
                    dom_path=reference.dom_path,
                    rel=reference.rel,
                    media=reference.media,
                    type_hint=reference.type_hint,
                    as_hint=reference.as_hint,
                    srcset_descriptor=reference.srcset_descriptor,
                    alt_text=reference.alt_text,
                    title=reference.title,
                    width_attribute=reference.width_attribute,
                    height_attribute=reference.height_attribute,
                    in_scope=result.in_scope,
                    scope_decision=result.decision,
                    exclusion_reason=result.exclusion_reason,
                )
            )
            self._discovered_resource_ids.add(target.id)
            self._resource_reference_occurrence_count += 1

    def _replace_snapshot_outcome(
        self,
        scan: Scan,
        canonical: ResourceSnapshot,
        attempt_snapshot: ResourceSnapshot,
    ) -> None:
        if canonical.fetch_state == "failed":
            scan.failed_count = max(0, scan.failed_count - 1)
        for column in ResourceSnapshot.__table__.columns:
            if column.name in {"id", "scan_id", "resource_id", "requested_url", "crawl_depth"}:
                continue
            setattr(canonical, column.name, getattr(attempt_snapshot, column.name))

    def _record_attempt(
        self,
        scan: Scan,
        canonical: ResourceSnapshot,
        attempt_snapshot: ResourceSnapshot,
        attempt_number: int,
        started_at: datetime,
        finished_at: datetime,
        decision: RetryDecision,
    ) -> None:
        if attempt_snapshot.error_type:
            outcome = "failed"
        elif (attempt_snapshot.retrieval_http_status or 0) >= 400:
            outcome = "http_error"
        else:
            outcome = "succeeded"
        response_time_ms = attempt_snapshot.response_time_ms
        if response_time_ms is None:
            response_time_ms = max(0, int((finished_at - started_at).total_seconds() * 1000))
        self.db.add(
            StaticFetchAttempt(
                snapshot_id=canonical.id,
                attempt_number=attempt_number,
                started_at=started_at,
                finished_at=finished_at,
                requested_url=attempt_snapshot.requested_url,
                final_url=attempt_snapshot.final_url,
                retrieval_http_status=attempt_snapshot.retrieval_http_status,
                response_time_ms=response_time_ms,
                outcome=outcome,
                error_type=attempt_snapshot.error_type,
                error_message=(attempt_snapshot.error_message or "")[:BOUNDED_ERROR_MESSAGE_LENGTH]
                or None,
                redirect_chain=attempt_snapshot.redirect_chain or [],
                network_bytes_transferred=attempt_snapshot.network_bytes_transferred or 0,
                retryable=decision.retryable,
                retry_reason=decision.reason,
            )
        )
        scan.static_request_attempt_count += 1
        if attempt_number > 1:
            scan.static_retry_request_count += 1
        if attempt_snapshot.error_type == "connection_timeout":
            scan.static_connection_timeout_count += 1
        elif attempt_snapshot.error_type == "read_timeout":
            scan.static_read_timeout_count += 1
        elif attempt_snapshot.error_type in {
            "connection_error",
            "connection_reset",
            "dns_error",
            "transient_tls_disconnect",
            "certificate_validation_error",
            "tls_configuration_error",
        }:
            scan.static_connection_error_count += 1

    def _record_failure(
        self,
        scan: Scan,
        item: CrawlItem,
        error_type: str,
        message: str,
        final_url: str | None = None,
        http_status: int | None = None,
        response_headers: dict[str, Any] | None = None,
        redirect_chain: list[dict[str, Any]] | None = None,
    ) -> ResourceSnapshot:
        resource = self._resource(item.normalized)
        snapshot = ResourceSnapshot(
            scan_id=scan.id,
            resource_id=resource.id,
            requested_url=item.requested_url,
            final_url=final_url,
            http_status=http_status,
            content_type=None,
            encoding=None,
            crawl_depth=item.depth,
            fetched_at=datetime.now(UTC),
            response_time_ms=None,
            response_headers=response_headers,
            redirect_chain=redirect_chain or [],
            html_blob_id=None,
            raw_html_sha256=None,
            head_sha256=None,
            page_title=None,
            html_language=None,
            meta_description=None,
            meta_robots=None,
            canonical_url=None,
            parsed_head_json=None,
            fetch_state="failed",
            error_type=error_type,
            error_message=message,
        )
        scan.failed_count += 1
        self.db.add(snapshot)
        self.db.flush()
        ensure_site_page(
            self.db,
            scan=scan,
            resource=resource,
            associated_at=snapshot.fetched_at,
        )
        return snapshot

    def _resource(self, normalized: NormalizedUrl) -> WebResource:
        cached = self._resource_cache.get(normalized.normalized_url)
        if cached is not None:
            return cached
        resource = get_or_create_resource(
            self.db,
            normalized,
            normalization_version=self._normalization_version,
        )
        self._resource_cache[normalized.normalized_url] = resource
        return resource

    @staticmethod
    def _update_counts(scan: Scan, discovered: int, fetched: int, queued: int) -> None:
        scan.discovered_count = discovered
        scan.fetched_count = fetched
        scan.queued_count = queued

    def _initial_queue(
        self, scan: Scan, initial: NormalizedUrl, scope: ScopeEngine
    ) -> deque[CrawlItem]:
        seeds = list(
            self.db.scalars(
                select(ScanSeed)
                .where(ScanSeed.scan_id == scan.id, ScanSeed.queue_state == "queued")
                .order_by(ScanSeed.created_at, ScanSeed.id)
            )
        )
        if not seeds:
            return deque([CrawlItem(initial, initial.normalized_url, 0, scope.policy_key(initial))])
        queue: deque[CrawlItem] = deque()
        for seed in seeds:
            if not seed.normalized_url:
                continue
            try:
                normalized = NormalizedUrl(
                    raw_url=seed.requested_url,
                    resolved_url=seed.requested_url,
                    normalized_url=seed.normalized_url,
                    scheme=seed.normalized_url.split(":", 1)[0],
                    host=seed.resource.host if seed.resource else "",
                    port=seed.resource.port if seed.resource else None,
                    path=seed.resource.path if seed.resource else "/",
                    query=seed.resource.query if seed.resource else "",
                )
            except ValueError:
                continue
            queue.append(
                CrawlItem(
                    normalized,
                    seed.requested_url,
                    seed.depth,
                    scope.policy_key(normalized),
                )
            )
        return queue or deque(
            [CrawlItem(initial, initial.normalized_url, 0, scope.policy_key(initial))]
        )

    def _mark_seed(self, scan_id: int, normalized_url: str, state: str) -> None:
        seed = self.db.scalar(
            select(ScanSeed).where(
                ScanSeed.scan_id == scan_id,
                ScanSeed.normalized_url == normalized_url,
            )
        )
        if seed:
            seed.queue_state = state

    def _cancel_requested(self) -> bool:
        return bool(self.should_cancel and self.should_cancel())

    def _raise_if_cancelled(self) -> None:
        if self._cancel_requested():
            raise _CrawlCancelled

    def _commit(self) -> None:
        if self.fence_domain_mutation is not None:
            self.fence_domain_mutation(self.db)
        self.db.commit()

    def _progress(self, scan: Scan) -> None:
        if self.progress_callback:
            self.progress_callback(scan)

    async def _sleep_with_cancellation(self, seconds: float, scan: Scan) -> None:
        remaining = seconds
        while remaining > 0:
            if self._cancel_requested():
                scan.status = "cancelled"
                return
            interval = min(0.25, remaining)
            await asyncio.sleep(interval)
            remaining -= interval


def _retry_decision(snapshot: ResourceSnapshot, config: ScopeConfig) -> RetryDecision:
    if snapshot.error_type in TRANSIENT_FETCH_ERRORS:
        return RetryDecision(True, snapshot.error_type)
    status = snapshot.retrieval_http_status
    if status not in TEMPORARY_HTTP_STATUSES:
        return RetryDecision(False)
    retry_after_ms = None
    if status in {429, 503}:
        retry_after_ms = _retry_after_ms(
            snapshot.retrieval_response_headers or {}, config.static_retry_max_delay_ms
        )
    return RetryDecision(True, f"http_{status}", retry_after_ms)


def _content_length(headers: dict[str, Any]) -> int | None:
    raw = next(
        (value for key, value in headers.items() if key.casefold() == "content-length"), None
    )
    try:
        value = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    return value if value is not None and value >= 0 else None


def _retry_delay_ms(
    config: ScopeConfig, completed_attempt_number: int, decision: RetryDecision
) -> int:
    exponential = config.static_retry_initial_delay_ms * (2 ** (completed_attempt_number - 1))
    base = min(config.static_retry_max_delay_ms, exponential)
    if decision.retry_after_ms is not None:
        base = max(base, decision.retry_after_ms)
    jitter_ceiling = min(250, int(base * 0.25))
    jitter = int(random.uniform(0, jitter_ceiling)) if jitter_ceiling else 0
    return int(min(config.static_retry_max_delay_ms, base + jitter))


def _retry_after_ms(headers: dict[str, Any], maximum_ms: int) -> int | None:
    raw = next(
        (str(value).strip() for key, value in headers.items() if key.lower() == "retry-after"),
        "",
    )
    if not raw:
        return None
    try:
        seconds = max(0.0, float(raw))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(raw)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            seconds = max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None
    return min(maximum_ms, int(seconds * 1000))


async def _validate_redirect(
    scope: ScopeEngine, url: str
) -> tuple[bool, str | None, str | None, str | None]:
    destination = scope.evaluate(url)
    if destination.normalized is None:
        return (
            False,
            destination.decision,
            destination.exclusion_reason or "Redirect location is invalid",
            None,
        )
    if destination.decision != "crawlable":
        return (
            False,
            "scope_excluded",
            destination.exclusion_reason or "Redirect left configured scope",
            destination.normalized.normalized_url,
        )
    return True, None, None, destination.normalized.normalized_url
