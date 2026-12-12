from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RenderCapabilitiesRead(BaseModel):
    public_assessment: dict[str, Any] | None = None
    defaults: dict[str, Any]
    limits: dict[str, dict[str, float]]
    supported_modes: list[str]
    browser_engine: str
    artifact_types: list[str]
    allowed_request_methods: list[str]
    service_workers: str
    task_probe_modes: list[str] = Field(default_factory=list)
    task_probe_scope_version: str | None = None
    task_probe_fence_version: str | None = None


class RenderedArtifactRead(BaseModel):
    id: int
    artifact_type: str
    width: int | None
    height: int | None
    media_type: str
    raw_byte_size: int
    stored_byte_size: int
    sha256: str
    metadata_json: dict[str, Any]


class RenderedObservationRead(BaseModel):
    id: int
    snapshot_id: int | None
    render_run_id: int | None = None
    render_run_target_id: int | None = None
    web_resource_id: int | None = None
    capture_state: str
    started_at: datetime | None
    finished_at: datetime | None
    requested_url: str
    final_url: str | None
    navigation_http_status: int | None
    document_title: str | None
    browser_engine: str
    browser_version: str | None
    playwright_version: str | None
    renderer_version: str
    browser_policy_version: str
    capture_schema_version: str
    user_agent: str | None
    viewport_width: int
    viewport_height: int
    device_scale_factor: float
    locale: str
    timezone_id: str
    color_scheme: str
    reduced_motion: str
    readiness_state: str | None
    load_event_reached: bool
    fonts_ready_reached: bool
    duration_ms: int | None
    configuration_fingerprint: str
    network_entry_count: int
    blocked_request_count: int
    console_message_count: int
    page_error_count: int
    warning_count: int
    network_truncated: bool
    console_truncated: bool
    page_errors_truncated: bool
    total_encoded_network_bytes: int
    error_type: str | None
    error_message: str | None
    warnings_json: list[dict[str, Any]] = Field(default_factory=list)
    artifacts: list[RenderedArtifactRead] = Field(default_factory=list)


class RenderedNetworkEntryRead(BaseModel):
    id: int
    sequence: int
    redacted_url: str
    url_sha256: str
    method: str
    resource_type: str | None
    is_main_navigation: bool
    is_navigation_request: bool
    request_started_offset_ms: int | None
    duration_ms: int | None
    response_status: int | None
    response_status_text: str | None
    response_mime_type: str | None
    encoded_data_length: int | None
    request_headers_json: dict[str, str]
    response_headers_json: dict[str, str]
    failure_reason: str | None
    blocked_by_policy: bool
    policy_reason: str | None
    model_config = {"from_attributes": True}


class RenderedConsoleMessageRead(BaseModel):
    id: int
    sequence: int
    message_type: str
    text: str
    source_url: str | None
    line_number: int | None
    column_number: int | None
    timestamp_offset_ms: int | None
    model_config = {"from_attributes": True}


class RenderedPageErrorRead(BaseModel):
    id: int
    sequence: int
    error_name: str | None
    message: str
    stack: str | None
    source_url: str | None
    timestamp_offset_ms: int | None
    model_config = {"from_attributes": True}


class RenderedEventList(BaseModel):
    items: list[Any]
    total: int
    limit: int
    offset: int


class RenderedObservationIndexItem(BaseModel):
    id: int
    snapshot_id: int | None
    render_run_target_id: int | None = None
    resource_id: int
    page_title: str | None
    static_final_url: str | None
    browser_final_url: str | None
    capture_state: str
    static_http_status: int | None
    navigation_http_status: int | None
    error_type: str | None
    error_message: str | None
    duration_ms: int | None
    warning_count: int
    blocked_request_count: int
    console_message_count: int
    page_error_count: int
    has_viewport_screenshot: bool
    has_full_page_screenshot: bool
    has_rendered_dom: bool
    finished_at: datetime | None


class RenderedObservationSummary(BaseModel):
    successful_renders: int
    no_content_responses: int
    redirect_responses: int
    http_error_responses: int
    rate_limited: int
    skipped_after_throttling: int
    technical_failures: int
    artifacts_retained: int


class RenderedObservationIndexList(BaseModel):
    items: list[RenderedObservationIndexItem]
    total: int
    limit: int
    offset: int
    summary: RenderedObservationSummary


class RenderRunCreate(BaseModel):
    resource_ids: list[int] = Field(min_length=1, max_length=1_000)
    configuration: dict[str, Any] = Field(default_factory=dict)
    trigger: str = "site_workspace"
    task_probe: Literal["keyboard-focus-v1", "native-disclosure-v1", "native-variant-v1"] | None = (
        None
    )

    @model_validator(mode="after")
    def validate_resource_ids(self) -> "RenderRunCreate":
        if len(self.resource_ids) != len(set(self.resource_ids)):
            raise ValueError("resource_ids cannot contain duplicates.")
        if self.trigger not in {"site_workspace", "page_workspace"}:
            raise ValueError("trigger is unsupported.")
        if self.task_probe is not None and len(self.resource_ids) != 1:
            raise ValueError("A task probe requires exactly one explicitly selected Page.")
        return self


class RenderRunRerender(BaseModel):
    target_ids: list[int] = Field(min_length=1, max_length=1_000)

    @model_validator(mode="after")
    def validate_target_ids(self) -> "RenderRunRerender":
        if len(self.target_ids) != len(set(self.target_ids)):
            raise ValueError("target_ids cannot contain duplicates.")
        return self


class RenderRunTargetRead(BaseModel):
    target_id: int
    position: int
    web_resource_id: int
    requested_url: str
    source_snapshot_id: int | None
    created_at: datetime
    evidence_deleted_at: datetime | None
    observation_id: int | None
    capture_state: str | None
    navigation_http_status: int | None
    duration_ms: int | None
    warning_count: int | None
    page_error_count: int | None
    has_page_artifacts: bool
    finished_at: datetime | None
    presentation_state: str


class RenderRunTargetList(BaseModel):
    items: list[RenderRunTargetRead]
    total: int
    limit: int
    offset: int


class RenderDeleteSelection(BaseModel):
    target_ids: list[int] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_target_ids(self) -> "RenderDeleteSelection":
        if len(self.target_ids) != len(set(self.target_ids)):
            raise ValueError("target_ids cannot contain duplicates.")
        return self


class LegacyRenderDeleteSelection(BaseModel):
    observation_ids: list[int] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_observation_ids(self) -> "LegacyRenderDeleteSelection":
        if len(self.observation_ids) != len(set(self.observation_ids)):
            raise ValueError("observation_ids cannot contain duplicates.")
        return self


class RenderDeleteConfirmation(BaseModel):
    confirmation: str


class RenderDeleteImpact(BaseModel):
    can_delete: bool
    reason: str | None = None
    targets_requested: int = 0
    observations: int = 0
    targets_already_without_evidence: int = 0
    runs: int = 0
    run_targets: int = 0
    deleted_targets: int = 0
    unattempted_targets: int = 0
    legacy_observations: int = 0
    network_rows: int = 0
    console_rows: int = 0
    page_error_rows: int = 0
    artifact_rows: int = 0
    artifact_blobs_referenced: int = 0
    exclusive_artifact_blobs: int = 0
    shared_artifact_blobs_retained: int = 0
    raw_bytes_reclaimable: int = 0
    stored_bytes_reclaimable: int = 0
    background_jobs: int = 0
    job_events: int = 0
    child_rerender_links_detached: int = 0


class RenderDeleteResult(BaseModel):
    deleted_observation_id: int | None = None
    deleted_run_id: int | None = None
    purged_site_id: int | None = None
    purged_scan_id: int | None = None
    targets_requested: int = 0
    observations_deleted: int = 0
    targets_already_without_evidence: int = 0
    runs_deleted: int = 0
    run_targets_deleted: int = 0
    network_rows_deleted: int = 0
    console_rows_deleted: int = 0
    page_error_rows_deleted: int = 0
    artifact_rows_deleted: int = 0
    artifact_blobs_referenced: int = 0
    artifact_blob_records_deleted: int = 0
    artifact_blob_files_deleted: int = 0
    shared_artifact_blobs_retained: int = 0
    raw_bytes_reclaimed: int = 0
    stored_bytes_reclaimed: int = 0
    background_jobs_deleted: int = 0
    job_events_deleted: int = 0
    child_rerender_links_detached: int = 0
    warnings: list[str] = Field(default_factory=list)


class RenderRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    website_property_id: int | None
    source_scan_id: int | None
    source_render_run_id: int | None
    status: str
    trigger: str
    configuration_json: dict[str, Any]
    target_count: int
    attempted_count: int
    completed_count: int
    failed_count: int
    skipped_count: int
    blocked_request_count: int
    artifact_count: int
    retained_observation_count: int = 0
    deleted_observation_count: int = 0
    unattempted_target_count: int = 0
    retained_artifact_count: int = 0
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_summary: str | None
    job_id: int | None = None
    presentation_status: str | None = None
    summary: RenderedObservationSummary


class RenderRunList(BaseModel):
    items: list[RenderRunRead]
    total: int
    limit: int
    offset: int


class RenderRunDetail(RenderRunRead):
    observations: RenderedObservationIndexList
