"""Read-only technology projection; never collect or write evidence."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crawler.public_assessment_scope import BROWSER_VERSION, exclusion
from app.crawler.technology_observations import MAX_HTML, MAX_ROWS, project
from app.database import get_db
from app.models import (
    RenderedNetworkEntry,
    RenderedObservation,
    RenderRun,
    RenderRunTarget,
    ResourceSnapshot,
    SitePage,
)
from app.services.scan_render_authority import resolve_scan_render_authority
from app.storage.content_store import BlobNotFoundError, LocalContentStore

router = APIRouter(prefix="/api")
DbSession = Annotated[Session, Depends(get_db)]


def _eligible_url(url: str | None, root: str) -> bool:
    if url is None:
        return False
    try:
        if exclusion(url, policy=BROWSER_VERSION) is not None:
            return False
        u, b = urlsplit(url), urlsplit(root)
        if u.scheme not in ("http", "https") or u.query or u.fragment or u.username is not None:
            return False
        if b.query or b.fragment or b.username is not None or not b.hostname:
            return False
        if (u.scheme, u.hostname, u.port or (443 if u.scheme == "https" else 80)) != (
            b.scheme, b.hostname, b.port or (443 if b.scheme == "https" else 80)
        ):
            return False
        path, base = unquote(u.path or "/", errors="strict"), unquote(b.path or "/", errors="strict")
        if any(c in path + base for c in "\\%?#@") or any(
            p in (".", "..") for p in (path + "/" + base).split("/")
        ):
            return False
        base = base.rstrip("/")
        return not base or path.rstrip("/") == base or path.startswith(base + "/")
    except (ValueError, UnicodeError):
        return False


def _network(
    db: Session, snapshot: ResourceSnapshot, site_id: int
) -> tuple[list[dict[str, Any]] | None, bool, dict[str, Any]]:
    """Read only the original scan-owned render; never substitute a manual rerender."""
    authority = resolve_scan_render_authority(db, snapshot.scan)
    if authority.authority != "render_run" or authority.render_run_id is None:
        return None, False, {"state": "original_render_unavailable"}
    run = db.get(RenderRun, authority.render_run_id)
    if (
        run is None
        or run.source_scan_id != snapshot.scan_id
        or run.website_property_id != site_id
        or run.trigger != "scan"
        or run.status not in ("completed", "completed_with_errors")
    ):
        return None, False, {"state": "original_render_unavailable"}
    observations = list(
        db.scalars(
            select(RenderedObservation)
            .where(
                RenderedObservation.render_run_id == run.id,
                RenderedObservation.snapshot_id == snapshot.id,
            )
            .limit(2)
        )
    )
    if len(observations) != 1:
        return None, False, {"state": "original_observation_missing_or_ambiguous"}
    obs = observations[0]
    target = db.get(RenderRunTarget, obs.render_run_target_id) if obs.render_run_target_id else None
    if (
        target is None
        or target.render_run_id != run.id
        or target.source_snapshot_id != snapshot.id
        or target.web_resource_id != snapshot.resource_id
        or obs.web_resource_id != snapshot.resource_id
        or target.evidence_deleted_at is not None
        or target.requested_url != snapshot.final_url
        or obs.requested_url != snapshot.final_url
        or obs.final_url != snapshot.final_url
        or obs.capture_state not in ("completed", "completed_with_warnings")
        or obs.navigation_http_status is None
        or not 200 <= obs.navigation_http_status < 300
        or obs.navigation_http_status in (204, 205, 206)
        or obs.finished_at is None
        or obs.finished_at.utcoffset() is None
    ):
        return None, False, {"state": "original_observation_ineligible"}
    binding = dict(
        render_run_id=run.id,
        render_run_target_id=target.id,
        observation_id=obs.id,
        observed_at=obs.finished_at.isoformat(),
        viewport_width=obs.viewport_width,
        viewport_height=obs.viewport_height,
        device_scale_factor=obs.device_scale_factor,
        capture_state=obs.capture_state,
        recorded_rows=obs.network_entry_count,
    )
    if not 0 <= obs.network_entry_count <= MAX_ROWS:
        return None, False, dict(binding, state="network_row_budget")
    rows = list(
        db.scalars(
            select(RenderedNetworkEntry)
            .where(RenderedNetworkEntry.rendered_observation_id == obs.id)
            .order_by(RenderedNetworkEntry.sequence, RenderedNetworkEntry.id)
            .limit(MAX_ROWS + 1)
        )
    )
    if len(rows) != obs.network_entry_count:
        return None, False, dict(binding, state="network_row_count_mismatch")
    # The digest binds the exact bounded detector input, not raw HTTP traffic.
    inputs = [
        dict(
            id=row.id,
            method=row.method,
            resource_type=row.resource_type,
            redacted_url=row.redacted_url,
            url_sha256=row.url_sha256,
            blocked_by_policy=row.blocked_by_policy,
            response_status=row.response_status,
            failure_reason=bool(row.failure_reason),
        )
        for row in rows
    ]
    digest = hashlib.sha256(
        json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    complete = (
        not obs.network_truncated
        and obs.load_event_reached
        and obs.blocked_request_count == 0
        and obs.page_error_count == 0
    )
    return inputs, complete, dict(binding, state="read", input_sha256=digest)


@router.get("/snapshots/{snapshot_id}/technology-observations")
def get_snapshot_technology_observations(
    snapshot_id: int, request: Request, db: DbSession
) -> dict[str, Any]:
    snapshot = db.get(ResourceSnapshot, snapshot_id)
    if snapshot is None:
        raise HTTPException(404, "Snapshot not found")
    scan = snapshot.scan
    site = scan.website_property
    if (
        site is None
        or not site.is_active
        or scan.status != "completed"
        or snapshot.fetch_state != "fetched"
        or snapshot.representation_kind != "html_page"
        or snapshot.http_status is None
        or not 200 <= snapshot.http_status < 300
        or snapshot.http_status in (204, 205, 206)
        or snapshot.final_url is None
        or snapshot.fetched_at is None
        or snapshot.fetched_at.utcoffset() is None
        or snapshot.raw_html_sha256 is None
        or snapshot.encoding is None
    ):
        raise HTTPException(409, "No eligible retained HTML observation")
    if not all(
        _eligible_url(url, site.normalized_base_url)
        for url in (scan.starting_url, snapshot.requested_url, snapshot.final_url)
    ):
        raise HTTPException(409, "Snapshot outside current technology projection scope")
    page = db.scalar(
        select(SitePage).where(
            SitePage.website_property_id == site.id,
            SitePage.resource_id == snapshot.resource_id,
            SitePage.workspace_state == "active",
        )
    )
    if page is None:
        raise HTTPException(409, "No active Page association")
    blob = snapshot.blob
    if blob is None:
        raise HTTPException(404, "Snapshot has no HTML blob")
    if not 0 < blob.raw_byte_size <= MAX_HTML or blob.sha256 != snapshot.raw_html_sha256:
        raise HTTPException(409, "Retained HTML budget or binding mismatch")
    store: LocalContentStore = request.app.state.content_store
    try:
        raw = store.get(blob)
        if len(raw) != blob.raw_byte_size or hashlib.sha256(raw).hexdigest() != blob.sha256:
            raise ValueError("Retained bytes do not match source")
        html = raw.decode(snapshot.encoding, errors="replace")
        network, complete, browser_binding = _network(db, snapshot, site.id)
        result = project(html, snapshot.final_url, network=network, network_complete=complete)
    except BlobNotFoundError as exc:
        raise HTTPException(404, "HTML blob is missing") from exc
    except (ValueError, LookupError, OSError, EOFError) as exc:
        raise HTTPException(409, "Retained technology projection unavailable") from exc
    if "\ufffd" in html:
        result["coverage"]["html"] = "partial"
        result["coverage"]["decoding_replacement"] = True
    result["source"] = dict(
        site_id=site.id,
        scan_id=scan.id,
        snapshot_id=snapshot.id,
        resource_id=snapshot.resource_id,
        document_url=snapshot.final_url,
        observed_at=snapshot.fetched_at.isoformat(),
        raw_sha256=blob.sha256,
        encoding=snapshot.encoding,
        browser=browser_binding,
        scope_policy=BROWSER_VERSION,
    )
    return result
