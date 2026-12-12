from __future__ import annotations

import os
import secrets
import socket
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.config import get_settings
from app.crawler.public_assessment_scope import (
    BROWSER_VERSION,
    CONTRACT_FIELD,
    LEGACY_BROWSER_VERSION,
    browser_contract,
    validate_browser_contract,
)
from app.models import (
    BackgroundJob,
    JobEvent,
    RenderRun,
    Scan,
    SourceRefresh,
    WebsiteProperty,
    WorkerInstance,
)
from app.models.assessment_claim import CLAIM_GUARD_V2
from app.schemas.jobs import WorkerHealth
from app.services.job_types import (
    ACTIVE_JOB_STATUSES,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_COMPLETED,
    JOB_STATUS_COMPLETED_WITH_ERRORS,
    JOB_STATUS_FAILED,
    JOB_STATUS_INTERRUPTED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
    JOB_TYPE_ACCESSIBILITY_RUN,
    JOB_TYPE_CATEGORY_RULE_EVALUATION,
    JOB_TYPE_FINDING_EVALUATION,
    JOB_TYPE_PERFORMANCE_RUN,
    JOB_TYPE_RENDER_RUN,
    JOB_TYPE_SCAN,
    JOB_TYPE_SCAN_COMPARISON_BUILD,
    JOB_TYPE_SCAN_PROJECTION_BUILD,
    JOB_TYPE_SOURCE_REFRESH,
    JOB_TYPE_STRUCTURED_CONTENT_BUILD,
    TERMINAL_JOB_STATUSES,
    ensure_transition,
)
from app.services.url_identity import inspect_url_identity_state


class StaleLeaseError(RuntimeError):
    pass


class DuplicateActiveJobError(RuntimeError):
    pass


@dataclass(frozen=True)
class ClaimedJob:
    job: BackgroundJob
    lease_token: str


def presentation_status(job: BackgroundJob, worker_health: WorkerHealth | None = None) -> str:
    if job.status == JOB_STATUS_RUNNING and job.cancellation_requested_at is not None:
        return "cancelling"
    if (
        job.status == JOB_STATUS_QUEUED
        and worker_health is not None
        and not worker_health.queued_work_has_worker
    ):
        return "waiting_for_worker"
    return job.status


def _compatible_browser(metadata: dict[str, Any]) -> bool:
    browser = metadata.get("browser")
    return (
        isinstance(browser, dict)
        and browser.get("public_assessment") == browser_contract()
        and browser.get("engine") == "chromium"
        and browser.get("chromium_installed") is True
        and browser.get("browser_policy_version") == "2"
        and all(
            isinstance(browser.get(key), str) and browser[key].strip()
            for key in ("browser_version", "playwright_version")
        )
    )


def has_assessment_claim_guard(db: Session) -> bool:
    return db.get_bind().dialect.name == "sqlite" and bool(
        db.scalar(
            text("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=:name"),
            {"name": CLAIM_GUARD_V2},
        )
    )


def _validate_assessment_configuration(configuration: dict[str, Any]) -> None:
    validate_browser_contract(configuration)
    if configuration.get("public_assessment_policy") == LEGACY_BROWSER_VERSION:
        raise ValueError("Retired assessment policy is read-only; use the new frozen policy")
    if (
        configuration.get("public_assessment_policy") == BROWSER_VERSION
        and configuration.get("allow_private_networks", False) is not False
    ):
        raise ValueError("Frozen assessment jobs require public destinations")


def _assessment_job(
    db: Session, site_id: int | None, configuration: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    _validate_assessment_configuration(configuration)
    if configuration.get("public_assessment_policy") != BROWSER_VERSION:
        site = db.get(WebsiteProperty, site_id) if site_id is not None else None
        if (
            site is not None
            and (site.scope_config or {}).get("public_assessment_policy")
            in (LEGACY_BROWSER_VERSION, BROWSER_VERSION)
        ):
            raise ValueError("Cannot queue a new Scan or Render Run below the frozen Site policy")
        return payload
    if not has_assessment_claim_guard(db):
        raise ValueError("Frozen assessment worker claim guard is unavailable")
    health = worker_health(db, get_settings().job_worker_offline_seconds)
    if (
        health.total_concurrency < 1
        or not health.online_workers
        or not all(_compatible_browser(w) for w in health.worker_capabilities)
    ):
        raise ValueError("Frozen assessment requires a compatible online worker pool")
    return {
        **payload,
        "public_assessment_policy": BROWSER_VERSION,
        CONTRACT_FIELD: browser_contract(),
    }


def validate_assessment_job(job: BackgroundJob, configuration: dict[str, Any]) -> None:
    _validate_assessment_configuration(configuration)
    validate_browser_contract(job.payload_json)
    frozen = configuration.get("public_assessment_policy")
    required = job.payload_json.get("public_assessment_policy")
    if (required is not None or frozen == BROWSER_VERSION) and not (
        required == frozen == BROWSER_VERSION
    ):
        raise ValueError("Assessment job and frozen Run policy differ")


def enqueue_scan_job(
    db: Session,
    scan: Scan,
    *,
    priority: int = 100,
    payload: dict[str, Any] | None = None,
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_SCAN,
        dedupe_key=f"scan:{scan.id}",
        scan_id=scan.id,
        website_property_id=scan.website_property_id,
        priority=priority,
        payload=_assessment_job(
            db, scan.website_property_id, scan.scope_config, payload or {"scan_id": scan.id}
        ),
    )


def enqueue_source_refresh_job(
    db: Session,
    refresh: SourceRefresh,
    *,
    priority: int = 100,
    payload: dict[str, Any] | None = None,
) -> BackgroundJob:
    source = refresh.url_source
    payload_json = payload or {"source_refresh_id": refresh.id}
    if source is not None:
        payload_json = {**payload_json, "source_id": source.id}
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_SOURCE_REFRESH,
        dedupe_key=f"source-refresh:{refresh.id}",
        source_refresh_id=refresh.id,
        website_property_id=source.website_property_id if source else None,
        priority=priority,
        payload=payload_json,
    )


def enqueue_scan_projection_job(
    db: Session,
    build_id: int,
    scan: Scan,
    *,
    priority: int = 110,
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_SCAN_PROJECTION_BUILD,
        dedupe_key=f"scan-projection-build:{build_id}",
        scan_id=scan.id,
        website_property_id=scan.website_property_id,
        priority=priority,
        payload={"scan_id": scan.id, "projection_build_id": build_id},
    )


def enqueue_scan_comparison_job(
    db: Session,
    build_id: int,
    comparison_id: int,
    site_id: int,
    *,
    priority: int = 120,
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_SCAN_COMPARISON_BUILD,
        dedupe_key=f"scan-comparison-build:{build_id}",
        scan_comparison_id=comparison_id,
        website_property_id=site_id,
        priority=priority,
        payload={"comparison_id": comparison_id, "comparison_build_id": build_id},
    )


def enqueue_category_rule_job(
    db: Session,
    run_id: int,
    site_id: int,
    *,
    priority: int = 105,
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_CATEGORY_RULE_EVALUATION,
        dedupe_key=f"category-rule-evaluation:{run_id}",
        website_property_id=site_id,
        priority=priority,
        payload={"run_id": run_id, "site_id": site_id, "rerun_requested": False},
    )


def enqueue_structured_content_job(
    db: Session,
    site_id: int,
    *,
    scan_id: int | None = None,
    limit: int | None = None,
    priority: int = 115,
    content_blob_ids: list[int] | None = None,
    collection_plan_id: int | None = None,
    collection_plan_batch_position: int | None = None,
) -> BackgroundJob:
    scope = f"scan-{scan_id}" if scan_id is not None else "site"
    limit_key = str(limit) if limit is not None else "all"
    active = list(
        db.scalars(
            select(BackgroundJob).where(
                BackgroundJob.job_type == JOB_TYPE_STRUCTURED_CONTENT_BUILD,
                BackgroundJob.website_property_id == site_id,
                BackgroundJob.status.in_(ACTIVE_JOB_STATUSES),
            )
        )
    )
    normalized_blob_ids = list(dict.fromkeys(content_blob_ids)) if content_blob_ids else None
    for job in active:
        if normalized_blob_ids is not None:
            if job.payload_json.get("content_blob_ids") == normalized_blob_ids:
                return job
        elif job.payload_json.get("scan_id") == scan_id and job.payload_json.get("limit") == limit:
            return job
    plan_key = (
        f":plan-{collection_plan_id}:batch-{collection_plan_batch_position}"
        if collection_plan_id is not None
        else ""
    )
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_STRUCTURED_CONTENT_BUILD,
        dedupe_key=(
            f"structured-content:{site_id}:{scope}:{limit_key}{plan_key}:"
            f"{datetime.now(UTC).isoformat()}"
        ),
        website_property_id=site_id,
        priority=priority,
        payload={
            "site_id": site_id,
            "scan_id": scan_id,
            "limit": limit,
            "content_blob_ids": normalized_blob_ids,
            "collection_plan_id": collection_plan_id,
            "collection_plan_batch_position": collection_plan_batch_position,
        },
    )


def enqueue_performance_run_job(
    db: Session, run_id: int, site_id: int, *, priority: int = 125
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_PERFORMANCE_RUN,
        dedupe_key=f"performance-run:{run_id}",
        performance_run_id=run_id,
        website_property_id=site_id,
        priority=priority,
        payload={"performance_run_id": run_id, "site_id": site_id},
    )


def enqueue_accessibility_run_job(
    db: Session, run_id: int, site_id: int, *, priority: int = 125
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_ACCESSIBILITY_RUN,
        dedupe_key=f"accessibility-run:{run_id}",
        accessibility_run_id=run_id,
        website_property_id=site_id,
        priority=priority,
        payload={"accessibility_run_id": run_id, "site_id": site_id},
    )


def enqueue_render_run_job(db: Session, run: RenderRun, *, priority: int = 125) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_RENDER_RUN,
        dedupe_key=f"render-run:{run.id}",
        render_run_id=run.id,
        website_property_id=run.website_property_id,
        priority=priority,
        payload=_assessment_job(
            db,
            run.website_property_id,
            run.configuration_json,
            {"render_run_id": run.id, "site_id": run.website_property_id},
        ),
    )


def enqueue_finding_evaluation_job(
    db: Session, evaluation_id: int, website_property_id: int, *, priority: int = 115
) -> BackgroundJob:
    return _enqueue_job(
        db,
        job_type=JOB_TYPE_FINDING_EVALUATION,
        dedupe_key=f"finding-evaluation:{evaluation_id}",
        website_property_id=website_property_id,
        priority=priority,
        payload={"finding_evaluation_id": evaluation_id, "site_id": website_property_id},
    )


def requeue_finding_evaluation_job(
    db: Session, evaluation_id: int, website_property_id: int, *, priority: int = 115
) -> BackgroundJob:
    """Requeue one terminal Finding attempt without changing its frozen input identity."""
    from app.models import FindingAssessment, FindingEvaluation

    evaluation = db.get(FindingEvaluation, evaluation_id)
    if evaluation is None or evaluation.website_property_id != website_property_id:
        raise ValueError("Finding evaluation not found.")
    job = db.scalar(
        select(BackgroundJob).where(
            BackgroundJob.dedupe_key == f"finding-evaluation:{evaluation_id}"
        )
    )
    if job is None:
        raise ValueError("Finding evaluation job not found.")
    if evaluation.status == "completed" or job.status == JOB_STATUS_COMPLETED:
        raise ValueError("Completed Finding evaluations cannot be retried.")
    if evaluation.status not in {"failed", "cancelled"}:
        raise ValueError("Only failed or cancelled Finding evaluations can be retried.")
    if job.status not in {JOB_STATUS_FAILED, JOB_STATUS_CANCELLED, JOB_STATUS_INTERRUPTED}:
        raise ValueError("Finding evaluation already has an active execution.")
    assessment_count = db.scalar(
        select(func.count(FindingAssessment.id)).where(
            FindingAssessment.finding_evaluation_id == evaluation.id
        )
    )
    if assessment_count:
        raise RuntimeError("A failed Finding evaluation contains committed assessments.")

    evaluation.status = "queued"
    evaluation.detected_count = 0
    evaluation.clear_count = 0
    evaluation.unknown_count = 0
    evaluation.created_finding_count = 0
    evaluation.resolved_finding_count = 0
    evaluation.reopened_finding_count = 0
    evaluation.assessment_count = 0
    evaluation.evaluation_checksum_sha256 = None
    evaluation.started_at = None
    evaluation.finished_at = None
    evaluation.failed_at = None
    evaluation.error_type = None
    evaluation.error_message = None

    now = datetime.now(UTC)
    previous_status = job.status
    job.status = JOB_STATUS_QUEUED
    job.priority = priority
    job.available_at = now
    job.claimed_at = None
    job.heartbeat_at = None
    job.lease_expires_at = None
    job.finished_at = None
    job.worker_id = None
    job.lease_token = None
    job.cancellation_requested_at = None
    job.cancelled_at = None
    job.error_type = None
    job.error_message = None
    job.error_details_json = None
    job.last_error_at = None
    job.result_json = None
    job.progress_version = 1
    job.progress_json = {"version": 1, "phase": "queued", "updated_at": now.isoformat()}
    job.current_operation = None
    job.progress_current = None
    job.progress_total = None
    job.progress_unit = None
    emit_event(
        db,
        job.id,
        "manually_requeued",
        "info",
        "Finding evaluation explicitly requeued.",
        {"previous_status": previous_status, "attempt_count": job.attempt_count},
    )
    db.flush()
    return job


def _enqueue_job(
    db: Session,
    *,
    job_type: str,
    dedupe_key: str,
    priority: int,
    payload: dict[str, Any],
    scan_id: int | None = None,
    source_refresh_id: int | None = None,
    scan_comparison_id: int | None = None,
    performance_run_id: int | None = None,
    accessibility_run_id: int | None = None,
    render_run_id: int | None = None,
    website_property_id: int | None = None,
) -> BackgroundJob:
    existing = db.scalar(select(BackgroundJob).where(BackgroundJob.dedupe_key == dedupe_key))
    if existing is not None:
        if existing.status in ACTIVE_JOB_STATUSES:
            return existing
        raise DuplicateActiveJobError(f"Job {dedupe_key} already exists.")
    now = datetime.now(UTC)
    job = BackgroundJob(
        job_type=job_type,
        status=JOB_STATUS_QUEUED,
        priority=priority,
        scan_id=scan_id,
        source_refresh_id=source_refresh_id,
        scan_comparison_id=scan_comparison_id,
        performance_run_id=performance_run_id,
        accessibility_run_id=accessibility_run_id,
        render_run_id=render_run_id,
        website_property_id=website_property_id,
        dedupe_key=dedupe_key,
        payload_json=payload,
        progress_version=1,
        progress_json={"version": 1, "phase": "queued", "updated_at": now.isoformat()},
        available_at=now,
        attempt_count=0,
        max_attempts=1,
    )
    db.add(job)
    db.flush()
    emit_event(db, job.id, "queued", "info", "Job queued.")
    return job


def claim_next_job(
    db: Session,
    *,
    worker_id: str,
    lease_seconds: float,
    now: datetime | None = None,
) -> ClaimedJob | None:
    if inspect_url_identity_state(db).maintenance_required:
        return None
    now = now or datetime.now(UTC)
    eligible = select(BackgroundJob)
    worker = db.scalar(select(WorkerInstance).where(WorkerInstance.worker_id == worker_id))
    policy = BackgroundJob.payload_json["public_assessment_policy"].as_string()
    if worker is None or not _compatible_browser(worker.metadata_json):
        eligible = eligible.where(policy.is_(None))
    else:
        eligible = eligible.where(or_(policy.is_(None), policy == BROWSER_VERSION))
    candidate = db.scalar(
        eligible.where(BackgroundJob.status == JOB_STATUS_QUEUED, BackgroundJob.available_at <= now)
        .order_by(
            BackgroundJob.priority.asc(),
            BackgroundJob.available_at.asc(),
            BackgroundJob.created_at.asc(),
            BackgroundJob.id.asc(),
        )
        .limit(1)
    )
    if candidate is None:
        return None
    lease_token = secrets.token_urlsafe(32)
    statement = (
        update(BackgroundJob)
        .where(BackgroundJob.id == candidate.id, BackgroundJob.status == JOB_STATUS_QUEUED)
        .values(
            status=JOB_STATUS_RUNNING,
            worker_id=worker_id,
            lease_token=lease_token,
            claimed_at=now,
            started_at=func.coalesce(BackgroundJob.started_at, now),
            heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            attempt_count=BackgroundJob.attempt_count + 1,
        )
    )
    result = cast(CursorResult[Any], db.execute(statement))
    if result.rowcount != 1:
        db.rollback()
        return None
    emit_event(
        db,
        candidate.id,
        "claimed",
        "info",
        "Job claimed by worker.",
        {"worker_id": worker_id},
    )
    db.commit()
    job = db.get(BackgroundJob, candidate.id)
    assert job is not None
    return ClaimedJob(job=job, lease_token=lease_token)


def heartbeat_job(
    db: Session,
    *,
    job_id: int,
    lease_token: str,
    lease_seconds: float,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    statement = (
        update(BackgroundJob)
        .where(
            BackgroundJob.id == job_id,
            BackgroundJob.status == JOB_STATUS_RUNNING,
            BackgroundJob.lease_token == lease_token,
        )
        .values(heartbeat_at=now, lease_expires_at=now + timedelta(seconds=lease_seconds))
    )
    result = cast(CursorResult[Any], db.execute(statement))
    if result.rowcount != 1:
        db.rollback()
        raise StaleLeaseError("Job lease is no longer active.")
    _touch_assigned_worker(db, job_id, now)
    db.commit()


def update_progress(
    db: Session,
    *,
    job_id: int,
    lease_token: str,
    lease_seconds: float,
    phase: str,
    current_operation: str | None = None,
    current: int | None = None,
    total: int | None = None,
    unit: str | None = None,
    counters: dict[str, int] | None = None,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    payload = {
        "version": 1,
        "phase": phase,
        "current_operation": current_operation,
        "current": current,
        "total": total,
        "unit": unit,
        "counters": counters or {},
        "updated_at": now.isoformat(),
    }
    statement = (
        update(BackgroundJob)
        .where(
            BackgroundJob.id == job_id,
            BackgroundJob.status == JOB_STATUS_RUNNING,
            BackgroundJob.lease_token == lease_token,
        )
        .values(
            progress_json=payload,
            current_operation=current_operation,
            progress_current=current,
            progress_total=total,
            progress_unit=unit,
            heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
        )
    )
    result = cast(CursorResult[Any], db.execute(statement))
    if result.rowcount != 1:
        db.rollback()
        raise StaleLeaseError("Job lease is no longer active.")
    _touch_assigned_worker(db, job_id, now)
    db.commit()


def guard_execution_ownership(
    db: Session,
    *,
    job_id: int,
    lease_token: str,
    lease_seconds: float,
    now: datetime | None = None,
) -> None:
    """Fence durable domain mutation inside the caller's current transaction."""
    now = now or datetime.now(UTC)
    result = cast(
        CursorResult[Any],
        db.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job_id,
                BackgroundJob.status == JOB_STATUS_RUNNING,
                BackgroundJob.lease_token == lease_token,
            )
            .values(heartbeat_at=now, lease_expires_at=now + timedelta(seconds=lease_seconds))
        ),
    )
    if result.rowcount != 1:
        db.rollback()
        raise StaleLeaseError("Job lease is no longer active.")


def guard_terminalization(
    db: Session,
    *,
    job_id: int,
    lease_token: str,
    lease_seconds: float,
    now: datetime | None = None,
) -> None:
    """Hold current ownership through a shared domain/job terminal transaction."""
    guard_execution_ownership(
        db,
        job_id=job_id,
        lease_token=lease_token,
        lease_seconds=lease_seconds,
        now=now,
    )


def _touch_assigned_worker(db: Session, job_id: int, now: datetime) -> None:
    worker_id = db.scalar(select(BackgroundJob.worker_id).where(BackgroundJob.id == job_id))
    if worker_id:
        db.execute(
            update(WorkerInstance)
            .where(WorkerInstance.worker_id == worker_id)
            .values(last_seen_at=now, status="online", stopped_at=None)
        )


def complete_job(
    db: Session,
    *,
    job_id: int,
    lease_token: str,
    status: str,
    result_json: dict[str, Any] | None = None,
) -> BackgroundJob:
    if status not in {JOB_STATUS_COMPLETED, JOB_STATUS_COMPLETED_WITH_ERRORS, JOB_STATUS_CANCELLED}:
        raise ValueError(f"Unsupported completion status: {status}")
    job = _locked_running_job(db, job_id, lease_token)
    ensure_transition(job.status, status)
    now = datetime.now(UTC)
    job.status = status
    job.result_json = result_json or {}
    job.finished_at = now
    job.lease_expires_at = None
    job.heartbeat_at = now
    if status == JOB_STATUS_CANCELLED:
        job.cancelled_at = now
    emit_event(db, job.id, status, "info", f"Job {status}.")
    db.commit()
    db.refresh(job)
    return job


def fail_job(
    db: Session,
    *,
    job_id: int,
    lease_token: str,
    error_type: str,
    error_message: str,
    interrupted: bool = False,
) -> BackgroundJob:
    job = _locked_running_job(db, job_id, lease_token)
    status = JOB_STATUS_INTERRUPTED if interrupted else JOB_STATUS_FAILED
    ensure_transition(job.status, status)
    now = datetime.now(UTC)
    job.status = status
    job.error_type = error_type
    job.error_message = error_message
    job.last_error_at = now
    job.finished_at = now
    job.lease_expires_at = None
    emit_event(db, job.id, status, "error", error_message, {"error_type": error_type})
    db.commit()
    db.refresh(job)
    return job


def request_cancellation(
    db: Session,
    job: BackgroundJob,
    message: str = "Cancellation requested.",
    *,
    commit: bool = True,
) -> BackgroundJob:
    if job.status in TERMINAL_JOB_STATUSES:
        return job
    now = datetime.now(UTC)
    if job.cancellation_requested_at is None:
        job.cancellation_requested_at = now
        emit_event(db, job.id, "cancellation_requested", "info", message)
    if job.status == JOB_STATUS_QUEUED:
        ensure_transition(job.status, JOB_STATUS_CANCELLED)
        job.status = JOB_STATUS_CANCELLED
        job.cancelled_at = now
        job.finished_at = now
        from app.services.job_lifecycle import stage_queued_cancellation

        stage_queued_cancellation(db, job, message, now=now)
        emit_event(db, job.id, "cancelled", "info", "Queued job cancelled.")
    if commit:
        db.commit()
        db.refresh(job)
    return job


def latest_job_for_scan(db: Session, scan_id: int) -> BackgroundJob | None:
    return db.scalar(
        select(BackgroundJob)
        .where(BackgroundJob.scan_id == scan_id)
        .order_by(BackgroundJob.created_at.desc(), BackgroundJob.id.desc())
        .limit(1)
    )


def latest_job_for_refresh(db: Session, refresh_id: int) -> BackgroundJob | None:
    return db.scalar(
        select(BackgroundJob)
        .where(BackgroundJob.source_refresh_id == refresh_id)
        .order_by(BackgroundJob.created_at.desc(), BackgroundJob.id.desc())
        .limit(1)
    )


def active_job_for_scan(db: Session, scan_id: int) -> BackgroundJob | None:
    return db.scalar(
        select(BackgroundJob)
        .where(BackgroundJob.scan_id == scan_id, BackgroundJob.status.in_(ACTIVE_JOB_STATUSES))
        .order_by(BackgroundJob.created_at.desc(), BackgroundJob.id.desc())
        .limit(1)
    )


def active_job_for_source_refresh(db: Session, refresh_id: int) -> BackgroundJob | None:
    return db.scalar(
        select(BackgroundJob)
        .where(
            BackgroundJob.source_refresh_id == refresh_id,
            BackgroundJob.status.in_(ACTIVE_JOB_STATUSES),
        )
        .order_by(BackgroundJob.created_at.desc(), BackgroundJob.id.desc())
        .limit(1)
    )


def active_job_for_comparison(db: Session, comparison_id: int) -> BackgroundJob | None:
    return db.scalar(
        select(BackgroundJob)
        .where(
            BackgroundJob.scan_comparison_id == comparison_id,
            BackgroundJob.status.in_(ACTIVE_JOB_STATUSES),
        )
        .order_by(BackgroundJob.created_at.desc(), BackgroundJob.id.desc())
        .limit(1)
    )


def register_worker(
    db: Session,
    *,
    worker_id: str,
    concurrency: int,
    metadata: dict[str, Any] | None = None,
) -> WorkerInstance:
    now = datetime.now(UTC)
    worker = db.scalar(select(WorkerInstance).where(WorkerInstance.worker_id == worker_id))
    if worker is None:
        worker = WorkerInstance(
            worker_id=worker_id,
            hostname=socket.gethostname(),
            process_id=os.getpid(),
            application_version=None,
            concurrency=concurrency,
            started_at=now,
            last_seen_at=now,
            status="online",
            metadata_json=metadata or {},
        )
        db.add(worker)
    else:
        worker.hostname = socket.gethostname()
        worker.process_id = os.getpid()
        worker.concurrency = concurrency
        worker.last_seen_at = now
        worker.stopped_at = None
        worker.status = "online"
        worker.metadata_json = metadata or {}
    db.commit()
    db.refresh(worker)
    return worker


def heartbeat_worker(db: Session, worker_id: str) -> None:
    worker = db.scalar(select(WorkerInstance).where(WorkerInstance.worker_id == worker_id))
    if worker:
        worker.last_seen_at = datetime.now(UTC)
        worker.status = "online"
        db.commit()


def stop_worker(db: Session, worker_id: str) -> None:
    worker = db.scalar(select(WorkerInstance).where(WorkerInstance.worker_id == worker_id))
    if worker:
        worker.stopped_at = datetime.now(UTC)
        worker.status = "stopped"
        db.commit()


def worker_health(db: Session, offline_threshold_seconds: float) -> WorkerHealth:
    cutoff = datetime.now(UTC) - timedelta(seconds=offline_threshold_seconds)
    online_workers = list(
        db.scalars(
            select(WorkerInstance).where(
                WorkerInstance.status == "online",
                WorkerInstance.last_seen_at >= cutoff,
            )
        )
    )
    queued_jobs = db.scalar(
        select(func.count(BackgroundJob.id)).where(BackgroundJob.status == JOB_STATUS_QUEUED)
    )
    return WorkerHealth(
        online_workers=len(online_workers),
        total_concurrency=sum(worker.concurrency for worker in online_workers),
        last_worker_heartbeat=max((worker.last_seen_at for worker in online_workers), default=None),
        queued_work_has_worker=not queued_jobs or bool(online_workers),
        offline_threshold_seconds=offline_threshold_seconds,
        worker_capabilities=[worker.metadata_json for worker in online_workers],
    )


def recover_expired_jobs(
    db: Session,
    *,
    lease_expired_before: datetime | None = None,
) -> int:
    now = datetime.now(UTC)
    cutoff = lease_expired_before or now
    recovery_token = f"recovery:{secrets.token_urlsafe(24)}"
    claimed_ids = list(
        db.scalars(
            update(BackgroundJob)
            .where(
                BackgroundJob.status == JOB_STATUS_RUNNING,
                BackgroundJob.lease_expires_at.is_not(None),
                BackgroundJob.lease_expires_at < cutoff,
            )
            .values(lease_token=recovery_token)
            .returning(BackgroundJob.id)
        )
    )
    db.expire_all()
    recovered = 0
    for job_id in claimed_ids:
        job = db.get(BackgroundJob, job_id)
        if job is None:
            continue
        if reconcile_job_with_domain(db, job):
            recovered += 1
            continue
        ensure_transition(job.status, JOB_STATUS_INTERRUPTED)
        job.status = JOB_STATUS_INTERRUPTED
        job.finished_at = now
        job.error_type = "lease_expired"
        job.error_message = "Worker lease expired before completion."
        from app.services.job_lifecycle import stage_domain_interrupted

        stage_domain_interrupted(db, job, "lease_expired", now=now)
        emit_event(db, job.id, "lease_expired", "warning", "Worker lease expired.")
        emit_event(db, job.id, "interrupted", "warning", "Job interrupted by recovery.")
        recovered += 1
    db.commit()
    return recovered


def reconcile_job_with_domain(db: Session, job: BackgroundJob) -> bool:
    from app.services.job_lifecycle import reconcile_domain_status

    domain_status = reconcile_domain_status(db, job)
    if domain_status not in TERMINAL_JOB_STATUSES:
        return False
    if job.status in TERMINAL_JOB_STATUSES:
        return False
    from app.services.job_followups import ensure_required_followups

    ensure_required_followups(db, job)
    ensure_transition(job.status, domain_status)
    job.status = domain_status
    job.finished_at = datetime.now(UTC)
    job.lease_expires_at = None
    emit_event(db, job.id, "reconciled", "info", "Job reconciled from domain status.")
    db.commit()
    return True


def emit_event(
    db: Session,
    job_id: int,
    event_type: str,
    level: str,
    message: str,
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        JobEvent(
            job_id=job_id,
            event_type=event_type,
            level=level,
            message=message,
            data_json=data or {},
        )
    )


def with_session(session_factory: Callable[[], Session], fn: Callable[[Session], Any]) -> Any:
    with session_factory() as db:
        return fn(db)


def _locked_running_job(db: Session, job_id: int, lease_token: str) -> BackgroundJob:
    job = db.scalar(
        select(BackgroundJob).where(
            BackgroundJob.id == job_id,
            BackgroundJob.status == JOB_STATUS_RUNNING,
            BackgroundJob.lease_token == lease_token,
        )
    )
    if job is None:
        raise StaleLeaseError("Job lease is no longer active.")
    return job
