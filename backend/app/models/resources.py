from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Connection,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.database import UTCDateTime as DateTime
from app.models.assessment_claim import CREATE_CLAIM_GUARD_V2

if TYPE_CHECKING:
    from app.models.accessibility import AccessibilityRun
    from app.models.ai_documents import AiDocumentRefresh
    from app.models.performance import PerformanceRun
    from app.models.rendered import RenderedObservation, RenderRun


class Scan(Base):
    __tablename__ = "scans"

    id: Mapped[int] = mapped_column(primary_key=True)
    website_property_id: Mapped[int | None] = mapped_column(
        ForeignKey("website_properties.id"), index=True
    )
    starting_url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), index=True, default="queued")
    scope_config: Mapped[dict[str, Any]] = mapped_column(JSON)
    url_normalization_version: Mapped[str] = mapped_column(
        String(64), default="url-normalization-v1", index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovered_count: Mapped[int] = mapped_column(Integer, default=0)
    fetched_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    queued_count: Mapped[int] = mapped_column(Integer, default=0)
    conditional_request_count: Mapped[int] = mapped_column(Integer, default=0)
    not_modified_count: Mapped[int] = mapped_column(Integer, default=0)
    parse_reuse_count: Mapped[int] = mapped_column(Integer, default=0)
    full_parse_count: Mapped[int] = mapped_column(Integer, default=0)
    network_bytes_transferred: Mapped[int] = mapped_column(Integer, default=0)
    reused_content_bytes: Mapped[int] = mapped_column(Integer, default=0)
    rendered_selected_count: Mapped[int] = mapped_column(Integer, default=0)
    # Retained for pre-RenderRun history; modern execution outcomes belong to RenderRun.
    rendered_attempted_count: Mapped[int] = mapped_column(Integer, default=0)
    rendered_completed_count: Mapped[int] = mapped_column(Integer, default=0)
    rendered_failed_count: Mapped[int] = mapped_column(Integer, default=0)
    rendered_skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    rendered_blocked_request_count: Mapped[int] = mapped_column(Integer, default=0)
    rendered_artifact_count: Mapped[int] = mapped_column(Integer, default=0)
    static_request_attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    static_retry_request_count: Mapped[int] = mapped_column(Integer, default=0)
    static_recovered_after_retry_count: Mapped[int] = mapped_column(Integer, default=0)
    static_retry_exhausted_count: Mapped[int] = mapped_column(Integer, default=0)
    static_connection_timeout_count: Mapped[int] = mapped_column(Integer, default=0)
    static_read_timeout_count: Mapped[int] = mapped_column(Integer, default=0)
    static_connection_error_count: Mapped[int] = mapped_column(Integer, default=0)
    html_page_observed_count: Mapped[int] = mapped_column(Integer, default=0)
    resource_observed_count: Mapped[int] = mapped_column(Integer, default=0)
    resource_discovered_count: Mapped[int] = mapped_column(Integer, default=0)
    resource_reference_occurrence_count: Mapped[int] = mapped_column(Integer, default=0)
    stop_reason: Mapped[str | None] = mapped_column(String(128))
    fatal_error_message: Mapped[str | None] = mapped_column(Text)

    snapshots: Mapped[list["ResourceSnapshot"]] = relationship(back_populates="scan")
    website_property: Mapped["WebsiteProperty | None"] = relationship(back_populates="scans")
    seeds: Mapped[list["ScanSeed"]] = relationship(
        back_populates="scan", cascade="all, delete-orphan"
    )
    jobs: Mapped[list["BackgroundJob"]] = relationship(
        back_populates="scan", cascade="all, delete-orphan"
    )
    notes: Mapped[list["Note"]] = relationship(back_populates="scan", cascade="all, delete-orphan")

    @property
    def website_property_name(self) -> str | None:
        return self.website_property.name if self.website_property else None

    @property
    def website_property_base_url(self) -> str | None:
        return self.website_property.base_url if self.website_property else None

    @property
    def website_property_display_timezone(self) -> str | None:
        return self.website_property.display_timezone if self.website_property else None


class WebsiteProperty(Base):
    __tablename__ = "website_properties"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    base_url: Mapped[str] = mapped_column(Text)
    normalized_base_url: Mapped[str] = mapped_column(Text, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    group_key: Mapped[str] = mapped_column(String(64), index=True)
    locale: Mapped[str | None] = mapped_column(String(32), index=True)
    platform_key: Mapped[str] = mapped_column(String(64), index=True)
    ownership_key: Mapped[str] = mapped_column(String(64), index=True)
    display_timezone: Mapped[str | None] = mapped_column(String(255))
    scope_config: Mapped[dict[str, Any]] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    scans: Mapped[list[Scan]] = relationship(back_populates="website_property")
    url_sources: Mapped[list["UrlSource"]] = relationship(
        back_populates="website_property", cascade="all, delete-orphan"
    )
    site_pages: Mapped[list["SitePage"]] = relationship(
        back_populates="website_property", cascade="all, delete-orphan"
    )
    inventory_suppressions: Mapped[list["SiteInventorySuppression"]] = relationship(
        back_populates="website_property", cascade="all, delete-orphan"
    )
    page_categories: Mapped[list["PageCategory"]] = relationship(
        back_populates="website_property", cascade="all, delete-orphan"
    )
    notes: Mapped[list["Note"]] = relationship(
        back_populates="website_property", cascade="all, delete-orphan"
    )


class WebResource(Base):
    __tablename__ = "web_resources"

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_type: Mapped[str] = mapped_column(String(32), default="page")
    normalization_version: Mapped[str] = mapped_column(
        String(64), default="url-normalization-v1", index=True
    )
    normalized_url: Mapped[str] = mapped_column(Text, nullable=False)
    scheme: Mapped[str] = mapped_column(String(16), index=True)
    host: Mapped[str] = mapped_column(String(255), index=True)
    port: Mapped[int | None] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(Text)
    query: Mapped[str] = mapped_column(Text, default="")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    snapshots: Mapped[list["ResourceSnapshot"]] = relationship(back_populates="resource")
    source_entries: Mapped[list["UrlSourceEntry"]] = relationship(back_populates="resource")
    source_entry_observations: Mapped[list["SourceEntryObservation"]] = relationship(
        back_populates="resource"
    )
    scan_seeds: Mapped[list["ScanSeed"]] = relationship(back_populates="resource")
    site_pages: Mapped[list["SitePage"]] = relationship(back_populates="resource")
    resource_reference_occurrences: Mapped[list["ResourceReferenceOccurrence"]] = relationship(
        back_populates="target_resource"
    )

    __table_args__ = (
        UniqueConstraint(
            "normalization_version",
            "normalized_url",
            name="uq_web_resource_version_url",
        ),
        Index(
            "ix_web_resources_version_host",
            "normalization_version",
            "host",
        ),
    )


class UrlIdentityMigration(Base):
    __tablename__ = "url_identity_migrations"

    id: Mapped[int] = mapped_column(primary_key=True)
    implementation_version: Mapped[str] = mapped_column(String(64))
    reconciliation_schema_version: Mapped[str] = mapped_column(String(64))
    source_normalization_version: Mapped[str] = mapped_column(String(64))
    target_normalization_version: Mapped[str] = mapped_column(String(64))
    reconciliation_manifest_sha256: Mapped[str] = mapped_column(String(64), index=True)
    reconciliation_source_fingerprint: Mapped[str] = mapped_column(String(64))
    operation_plan_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    counts_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    backup_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pre_migration_fingerprint: Mapped[str] = mapped_column(String(64))
    post_migration_fingerprint: Mapped[str | None] = mapped_column(String(64))
    post_migration_write_fingerprint: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    mappings: Mapped[list["UrlIdentityMigrationMapping"]] = relationship(
        back_populates="migration", cascade="all, delete-orphan"
    )
    aliases: Mapped[list["WebResourceAlias"]] = relationship(
        back_populates="migration", cascade="all, delete-orphan"
    )


class UrlIdentityState(Base):
    __tablename__ = "url_identity_state"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    active_normalization_version: Mapped[str] = mapped_column(String(64))
    reconciliation_required: Mapped[bool] = mapped_column(default=True)
    active_migration_id: Mapped[int | None] = mapped_column(
        ForeignKey("url_identity_migrations.id", ondelete="SET NULL")
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (CheckConstraint("id = 1", name="ck_url_identity_state_singleton"),)


class UrlIdentityMigrationMapping(Base):
    __tablename__ = "url_identity_migration_mappings"

    id: Mapped[int] = mapped_column(primary_key=True)
    migration_id: Mapped[int] = mapped_column(
        ForeignKey("url_identity_migrations.id", ondelete="CASCADE"), index=True
    )
    old_resource_id: Mapped[int] = mapped_column(Integer, index=True)
    new_resource_id: Mapped[int] = mapped_column(
        ForeignKey("web_resources.id", ondelete="RESTRICT"), index=True
    )
    mapping_kind: Mapped[str] = mapped_column(String(32), index=True)
    candidate_identity_hash: Mapped[str | None] = mapped_column(String(64))
    is_primary: Mapped[bool] = mapped_column(default=False)
    source_normalization_version: Mapped[str] = mapped_column(String(64))
    target_normalization_version: Mapped[str] = mapped_column(String(64))

    migration: Mapped[UrlIdentityMigration] = relationship(back_populates="mappings")

    __table_args__ = (
        UniqueConstraint(
            "migration_id",
            "old_resource_id",
            "new_resource_id",
            name="uq_url_identity_migration_mapping",
        ),
    )


class WebResourceAlias(Base):
    __tablename__ = "web_resource_aliases"

    legacy_resource_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_resource_id: Mapped[int] = mapped_column(
        ForeignKey("web_resources.id", ondelete="RESTRICT"), index=True
    )
    migration_id: Mapped[int] = mapped_column(
        ForeignKey("url_identity_migrations.id", ondelete="CASCADE"), index=True
    )
    alias_reason: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    migration: Mapped[UrlIdentityMigration] = relationship(back_populates="aliases")


class ContentBlob(Base):
    __tablename__ = "content_blobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    storage_key: Mapped[str] = mapped_column(Text, unique=True)
    compression_type: Mapped[str] = mapped_column(String(32), default="gzip")
    content_type: Mapped[str | None] = mapped_column(Text)
    encoding: Mapped[str | None] = mapped_column(String(64))
    raw_byte_size: Mapped[int] = mapped_column(Integer)
    stored_byte_size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    parse_artifacts: Mapped[list["HtmlParseArtifact"]] = relationship(back_populates="content_blob")
    structured_content_artifacts: Mapped[list["HtmlStructuredContentArtifact"]] = relationship(
        back_populates="content_blob", cascade="all, delete-orphan"
    )


class HtmlStructuredContentArtifact(Base):
    __tablename__ = "html_structured_content_artifacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    content_blob_id: Mapped[int] = mapped_column(
        ForeignKey("content_blobs.id", ondelete="CASCADE"), index=True
    )
    extractor_version: Mapped[str] = mapped_column(String(64))
    extractor_config_version: Mapped[str] = mapped_column(String(64))
    extraction_state: Mapped[str] = mapped_column(String(32), index=True)
    document_profile: Mapped[str] = mapped_column(String(32), index=True)
    section_count: Mapped[int] = mapped_column(Integer, default=0)
    heading_count: Mapped[int] = mapped_column(Integer, default=0)
    heading_counts_json: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    document_word_count: Mapped[int] = mapped_column(Integer, default=0)
    document_character_count: Mapped[int] = mapped_column(Integer, default=0)
    document_text_sha256: Mapped[str] = mapped_column(String(64), index=True)
    outline_sha256: Mapped[str] = mapped_column(String(64), index=True)
    is_truncated: Mapped[bool] = mapped_column(default=False, index=True)
    truncation_reasons_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    node_count: Mapped[int] = mapped_column(Integer, default=0)
    canonical_document_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    markdown_renderer_version: Mapped[str | None] = mapped_column(String(64), index=True)
    markdown_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    markdown_character_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    content_blob: Mapped[ContentBlob] = relationship(back_populates="structured_content_artifacts")
    sections: Mapped[list["HtmlStructuredContentSection"]] = relationship(
        back_populates="artifact",
        cascade="all, delete-orphan",
        order_by="HtmlStructuredContentSection.position",
        foreign_keys="HtmlStructuredContentSection.artifact_id",
    )
    nodes: Mapped[list["HtmlStructuredContentNode"]] = relationship(
        back_populates="artifact",
        cascade="all, delete-orphan",
        order_by="HtmlStructuredContentNode.position",
        foreign_keys="HtmlStructuredContentNode.artifact_id",
    )

    __table_args__ = (
        UniqueConstraint(
            "content_blob_id",
            "extractor_version",
            "extractor_config_version",
            name="uq_html_structured_content_artifact_identity",
        ),
        Index(
            "ix_html_structured_content_artifacts_blob_state",
            "content_blob_id",
            "extraction_state",
        ),
    )


class HtmlStructuredContentSection(Base):
    __tablename__ = "html_structured_content_sections"

    id: Mapped[int] = mapped_column(primary_key=True)
    artifact_id: Mapped[int] = mapped_column(
        ForeignKey("html_structured_content_artifacts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    parent_section_id: Mapped[int | None] = mapped_column(
        ForeignKey("html_structured_content_sections.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32), index=True)
    heading_level: Mapped[int | None] = mapped_column(Integer)
    heading_text: Mapped[str | None] = mapped_column(Text)
    heading_dom_path: Mapped[str | None] = mapped_column(Text)
    region_key: Mapped[str] = mapped_column(String(32), index=True)
    region_dom_path: Mapped[str | None] = mapped_column(Text)
    direct_text: Mapped[str] = mapped_column(Text, default="")
    direct_text_sha256: Mapped[str] = mapped_column(String(64), index=True)
    section_sha256: Mapped[str] = mapped_column(String(64), index=True)
    subtree_sha256: Mapped[str] = mapped_column(String(64), index=True)
    direct_word_count: Mapped[int] = mapped_column(Integer, default=0)
    direct_character_count: Mapped[int] = mapped_column(Integer, default=0)
    subtree_word_count: Mapped[int] = mapped_column(Integer, default=0)
    subtree_character_count: Mapped[int] = mapped_column(Integer, default=0)
    child_count: Mapped[int] = mapped_column(Integer, default=0)
    descendant_count: Mapped[int] = mapped_column(Integer, default=0)
    block_count: Mapped[int] = mapped_column(Integer, default=0)
    has_direct_content: Mapped[bool] = mapped_column(default=False)

    artifact: Mapped[HtmlStructuredContentArtifact] = relationship(
        back_populates="sections", foreign_keys=[artifact_id]
    )
    parent: Mapped["HtmlStructuredContentSection | None"] = relationship(
        remote_side=[id], foreign_keys=[parent_section_id]
    )

    __table_args__ = (
        UniqueConstraint("artifact_id", "position", name="uq_structured_section_position"),
        CheckConstraint(
            "heading_level IS NULL OR (heading_level >= 1 AND heading_level <= 6)",
            name="ck_structured_section_heading_level",
        ),
        Index(
            "ix_html_structured_content_sections_artifact_position",
            "artifact_id",
            "position",
        ),
    )


class HtmlStructuredContentNode(Base):
    __tablename__ = "html_structured_content_nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    artifact_id: Mapped[int] = mapped_column(
        ForeignKey("html_structured_content_artifacts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    parent_node_id: Mapped[int | None] = mapped_column(
        ForeignKey("html_structured_content_nodes.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32), index=True)
    depth: Mapped[int] = mapped_column(Integer)
    source_tag: Mapped[str | None] = mapped_column(String(128))
    source_dom_path: Mapped[str | None] = mapped_column(Text)
    region_key: Mapped[str] = mapped_column(String(32), index=True)
    region_dom_path: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    inline_json: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)
    source_attributes_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    semantic_json: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    semantic_sha256: Mapped[str] = mapped_column(String(64), index=True)
    subtree_sha256: Mapped[str] = mapped_column(String(64), index=True)
    child_count: Mapped[int] = mapped_column(Integer, default=0)
    descendant_count: Mapped[int] = mapped_column(Integer, default=0)

    artifact: Mapped[HtmlStructuredContentArtifact] = relationship(
        back_populates="nodes", foreign_keys=[artifact_id]
    )
    parent: Mapped["HtmlStructuredContentNode | None"] = relationship(
        remote_side=[id], foreign_keys=[parent_node_id]
    )

    __table_args__ = (
        UniqueConstraint("artifact_id", "position", name="uq_structured_node_position"),
        Index("ix_html_structured_content_nodes_artifact_position", "artifact_id", "position"),
        Index(
            "ix_html_structured_content_nodes_artifact_parent_position",
            "artifact_id",
            "parent_node_id",
            "position",
        ),
    )


class HtmlParseArtifact(Base):
    __tablename__ = "html_parse_artifacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    content_blob_id: Mapped[int] = mapped_column(
        ForeignKey("content_blobs.id", ondelete="CASCADE"), index=True
    )
    parser_version: Mapped[str] = mapped_column(String(64))
    parser_config_version: Mapped[str] = mapped_column(String(64))
    resolution_base_url: Mapped[str] = mapped_column(Text)
    page_title: Mapped[str | None] = mapped_column(Text)
    html_language: Mapped[str | None] = mapped_column(String(64))
    meta_description: Mapped[str | None] = mapped_column(Text)
    meta_robots: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text)
    document_encoding: Mapped[str | None] = mapped_column(String(64))
    viewport: Mapped[str | None] = mapped_column(Text)
    head_sha256: Mapped[str] = mapped_column(String(64), index=True)
    parsed_head_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    anchor_count: Mapped[int] = mapped_column(Integer, default=0)
    resource_reference_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    content_blob: Mapped[ContentBlob] = relationship(back_populates="parse_artifacts")
    anchors: Mapped[list["HtmlParseAnchor"]] = relationship(
        back_populates="parse_artifact", cascade="all, delete-orphan"
    )
    resource_references: Mapped[list["HtmlParseResourceReference"]] = relationship(
        back_populates="parse_artifact", cascade="all, delete-orphan"
    )
    snapshots: Mapped[list["ResourceSnapshot"]] = relationship(back_populates="parse_artifact")

    __table_args__ = (
        UniqueConstraint(
            "content_blob_id",
            "parser_version",
            "parser_config_version",
            "resolution_base_url",
            name="uq_html_parse_artifact_identity",
        ),
    )


class HtmlParseAnchor(Base):
    __tablename__ = "html_parse_anchors"

    id: Mapped[int] = mapped_column(primary_key=True)
    parse_artifact_id: Mapped[int] = mapped_column(
        ForeignKey("html_parse_artifacts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    raw_href: Mapped[str | None] = mapped_column(Text)
    resolved_url: Mapped[str | None] = mapped_column(Text)
    anchor_text: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    aria_label: Mapped[str | None] = mapped_column(Text)
    rel: Mapped[str | None] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(String(128))
    dom_path: Mapped[str | None] = mapped_column(Text)
    link_role: Mapped[str | None] = mapped_column(String(32))
    link_role_rule: Mapped[str | None] = mapped_column(String(64))
    link_context_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    parse_artifact: Mapped[HtmlParseArtifact] = relationship(back_populates="anchors")

    __table_args__ = (
        UniqueConstraint("parse_artifact_id", "position", name="uq_parse_anchor_position"),
        Index("ix_parse_anchor_artifact_position", "parse_artifact_id", "position"),
    )


class HtmlParseResourceReference(Base):
    __tablename__ = "html_parse_resource_references"

    id: Mapped[int] = mapped_column(primary_key=True)
    parse_artifact_id: Mapped[int] = mapped_column(
        ForeignKey("html_parse_artifacts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    relation_type: Mapped[str] = mapped_column(String(32), index=True)
    element_tag: Mapped[str] = mapped_column(String(32))
    attribute_name: Mapped[str] = mapped_column(String(32))
    raw_url: Mapped[str | None] = mapped_column(Text)
    resolved_url: Mapped[str | None] = mapped_column(Text)
    inferred_kind: Mapped[str] = mapped_column(String(32), index=True)
    classification_rule: Mapped[str] = mapped_column(String(64))
    dom_path: Mapped[str | None] = mapped_column(Text)
    rel: Mapped[str | None] = mapped_column(Text)
    media: Mapped[str | None] = mapped_column(Text)
    type_hint: Mapped[str | None] = mapped_column(String(255))
    as_hint: Mapped[str | None] = mapped_column(String(64))
    srcset_descriptor: Mapped[str | None] = mapped_column(String(64))
    alt_text: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    width_attribute: Mapped[str | None] = mapped_column(String(32))
    height_attribute: Mapped[str | None] = mapped_column(String(32))
    crossorigin: Mapped[str | None] = mapped_column(String(64))
    loading: Mapped[str | None] = mapped_column(String(64))
    context_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    parse_artifact: Mapped[HtmlParseArtifact] = relationship(back_populates="resource_references")

    __table_args__ = (
        UniqueConstraint(
            "parse_artifact_id", "position", name="uq_parse_resource_reference_position"
        ),
        Index("ix_parse_resource_reference_artifact_position", "parse_artifact_id", "position"),
    )


class ResourceSnapshot(Base):
    __tablename__ = "resource_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"), index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("web_resources.id"), index=True)
    requested_url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer, index=True)
    content_type: Mapped[str | None] = mapped_column(Text)
    encoding: Mapped[str | None] = mapped_column(String(64))
    crawl_depth: Mapped[int] = mapped_column(Integer, index=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_time_ms: Mapped[int | None] = mapped_column(Integer)
    response_headers: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    redirect_chain: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    html_blob_id: Mapped[int | None] = mapped_column(ForeignKey("content_blobs.id"))
    parse_artifact_id: Mapped[int | None] = mapped_column(
        ForeignKey("html_parse_artifacts.id", ondelete="SET NULL"), index=True
    )
    reused_from_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("resource_snapshots.id", ondelete="SET NULL"), index=True
    )
    raw_html_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    head_sha256: Mapped[str | None] = mapped_column(String(64))
    page_title: Mapped[str | None] = mapped_column(Text)
    html_language: Mapped[str | None] = mapped_column(String(64))
    meta_description: Mapped[str | None] = mapped_column(Text)
    meta_robots: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text)
    parsed_head_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    fetch_state: Mapped[str] = mapped_column(String(32), index=True)
    error_type: Mapped[str | None] = mapped_column(String(64), index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    retrieval_method: Mapped[str | None] = mapped_column(String(64), index=True)
    parse_method: Mapped[str | None] = mapped_column(String(64), index=True)
    retrieval_http_status: Mapped[int | None] = mapped_column(Integer, index=True)
    retrieval_response_headers: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    network_bytes_transferred: Mapped[int | None] = mapped_column(Integer)
    request_variant_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)
    cache_control: Mapped[str | None] = mapped_column(Text)
    vary_header: Mapped[str | None] = mapped_column(Text)
    representation_kind: Mapped[str | None] = mapped_column(String(32), index=True)
    representation_rule: Mapped[str | None] = mapped_column(String(64))
    normalized_mime_type: Mapped[str | None] = mapped_column(String(255), index=True)
    file_extension: Mapped[str | None] = mapped_column(String(32), index=True)
    content_disposition_filename: Mapped[str | None] = mapped_column(String(255))
    declared_content_length: Mapped[int | None] = mapped_column(Integer)
    response_body_state: Mapped[str | None] = mapped_column(String(32))
    inspected_prefix_byte_count: Mapped[int] = mapped_column(Integer, default=0)

    scan: Mapped[Scan] = relationship(back_populates="snapshots")
    resource: Mapped[WebResource] = relationship(back_populates="snapshots")
    blob: Mapped[ContentBlob | None] = relationship()
    parse_artifact: Mapped[HtmlParseArtifact | None] = relationship(
        back_populates="snapshots", foreign_keys=[parse_artifact_id]
    )
    reused_from_snapshot: Mapped["ResourceSnapshot | None"] = relationship(
        remote_side=[id], foreign_keys=[reused_from_snapshot_id]
    )
    occurrences: Mapped[list["ResourceOccurrence"]] = relationship(back_populates="source_snapshot")
    resource_reference_occurrences: Mapped[list["ResourceReferenceOccurrence"]] = relationship(
        back_populates="source_snapshot", cascade="all, delete-orphan"
    )
    rendered_observation: Mapped["RenderedObservation | None"] = relationship(
        back_populates="snapshot", uselist=False
    )
    fetch_attempts: Mapped[list["StaticFetchAttempt"]] = relationship(
        back_populates="snapshot",
        cascade="all, delete-orphan",
        order_by="StaticFetchAttempt.attempt_number",
    )

    __table_args__ = (
        Index("ix_snapshot_scan_resource", "scan_id", "resource_id"),
        Index("ix_snapshot_resource_fetched", "resource_id", "fetched_at", "id"),
        Index("ix_snapshot_scan_representation", "scan_id", "representation_kind"),
        Index("ix_snapshot_resource_representation", "resource_id", "representation_kind"),
    )


class StaticFetchAttempt(Base):
    __tablename__ = "static_fetch_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("resource_snapshots.id", ondelete="CASCADE"), index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    requested_url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    retrieval_http_status: Mapped[int | None] = mapped_column(Integer, index=True)
    response_time_ms: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(32), index=True)
    error_type: Mapped[str | None] = mapped_column(String(64), index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    redirect_chain: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    network_bytes_transferred: Mapped[int] = mapped_column(Integer, default=0)
    retryable: Mapped[bool] = mapped_column(default=False, index=True)
    retry_reason: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    snapshot: Mapped[ResourceSnapshot] = relationship(back_populates="fetch_attempts")

    __table_args__ = (
        UniqueConstraint("snapshot_id", "attempt_number", name="uq_static_fetch_attempt"),
        CheckConstraint("attempt_number >= 1", name="ck_static_fetch_attempt_number"),
    )


class ResourceOccurrence(Base):
    __tablename__ = "resource_occurrences"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("resource_snapshots.id", ondelete="CASCADE"), index=True
    )
    relation_type: Mapped[str] = mapped_column(String(32), default="page_link", index=True)
    raw_href: Mapped[str | None] = mapped_column(Text)
    resolved_url: Mapped[str | None] = mapped_column(Text)
    normalized_target_url: Mapped[str | None] = mapped_column(Text, index=True)
    target_resource_id: Mapped[int | None] = mapped_column(
        ForeignKey("web_resources.id"), index=True
    )
    anchor_text: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    aria_label: Mapped[str | None] = mapped_column(Text)
    rel: Mapped[str | None] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(String(128))
    dom_path: Mapped[str | None] = mapped_column(Text)
    in_scope: Mapped[bool] = mapped_column(default=False)
    scope_decision: Mapped[str] = mapped_column(String(64), index=True)
    exclusion_reason: Mapped[str | None] = mapped_column(Text)
    link_role: Mapped[str | None] = mapped_column(String(32))
    link_role_rule: Mapped[str | None] = mapped_column(String(64))
    link_context_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    source_snapshot: Mapped[ResourceSnapshot] = relationship(back_populates="occurrences")
    target_resource: Mapped[WebResource | None] = relationship()

    __table_args__ = (
        Index("ix_occurrence_source_target", "source_snapshot_id", "target_resource_id"),
        Index("ix_occurrence_source_role", "source_snapshot_id", "link_role"),
        Index("ix_occurrence_target_role", "target_resource_id", "link_role"),
    )

    @property
    def link_role_label(self) -> str:
        if self.link_role is None:
            return "Unclassified legacy link"
        from app.crawler.link_roles import LINK_ROLE_LABELS

        return LINK_ROLE_LABELS.get(self.link_role, "Unknown")


class ResourceReferenceOccurrence(Base):
    __tablename__ = "resource_reference_occurrences"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("resource_snapshots.id", ondelete="CASCADE"), index=True
    )
    target_resource_id: Mapped[int] = mapped_column(ForeignKey("web_resources.id"), index=True)
    relation_type: Mapped[str] = mapped_column(String(32), index=True)
    element_tag: Mapped[str] = mapped_column(String(32))
    attribute_name: Mapped[str] = mapped_column(String(32))
    raw_url: Mapped[str | None] = mapped_column(Text)
    resolved_url: Mapped[str | None] = mapped_column(Text)
    normalized_target_url: Mapped[str] = mapped_column(Text, index=True)
    inferred_kind: Mapped[str] = mapped_column(String(32), index=True)
    classification_rule: Mapped[str] = mapped_column(String(64))
    dom_path: Mapped[str | None] = mapped_column(Text)
    rel: Mapped[str | None] = mapped_column(Text)
    media: Mapped[str | None] = mapped_column(Text)
    type_hint: Mapped[str | None] = mapped_column(String(255))
    as_hint: Mapped[str | None] = mapped_column(String(64))
    srcset_descriptor: Mapped[str | None] = mapped_column(String(64))
    alt_text: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    width_attribute: Mapped[str | None] = mapped_column(String(32))
    height_attribute: Mapped[str | None] = mapped_column(String(32))
    in_scope: Mapped[bool] = mapped_column(default=False)
    scope_decision: Mapped[str] = mapped_column(String(64), index=True)
    exclusion_reason: Mapped[str | None] = mapped_column(Text)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    source_snapshot: Mapped[ResourceSnapshot] = relationship(
        back_populates="resource_reference_occurrences"
    )
    target_resource: Mapped[WebResource] = relationship(
        back_populates="resource_reference_occurrences"
    )

    __table_args__ = (
        Index("ix_resource_reference_source_kind", "source_snapshot_id", "inferred_kind"),
        Index("ix_resource_reference_target_source", "target_resource_id", "source_snapshot_id"),
    )


class SitePage(Base):
    __tablename__ = "site_pages"

    id: Mapped[int] = mapped_column(primary_key=True)
    website_property_id: Mapped[int] = mapped_column(
        ForeignKey("website_properties.id", ondelete="CASCADE"), index=True
    )
    resource_id: Mapped[int] = mapped_column(ForeignKey("web_resources.id"), index=True)
    owner_label: Mapped[str | None] = mapped_column(String(128))
    workflow_status: Mapped[str] = mapped_column(String(32), default="unreviewed", index=True)
    workspace_state: Mapped[str] = mapped_column(String(16), default="active", index=True)
    suppressed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    website_property: Mapped[WebsiteProperty] = relationship(back_populates="site_pages")
    resource: Mapped[WebResource] = relationship(back_populates="site_pages")
    category_assignments: Mapped[list["PageCategoryAssignment"]] = relationship(
        back_populates="site_page", cascade="all, delete-orphan"
    )
    notes: Mapped[list["Note"]] = relationship(
        back_populates="site_page", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("website_property_id", "resource_id", name="uq_site_page_resource"),
        CheckConstraint(
            "workspace_state IN ('active', 'suppressed')", name="ck_site_page_workspace_state"
        ),
        Index("ix_site_page_site_workflow", "website_property_id", "workflow_status"),
        Index("ix_site_page_site_workspace", "website_property_id", "workspace_state"),
    )


class PageCategory(Base):
    __tablename__ = "page_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    website_property_id: Mapped[int] = mapped_column(
        ForeignKey("website_properties.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    normalized_name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    color_key: Mapped[str] = mapped_column(String(16), default="stone")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    website_property: Mapped[WebsiteProperty] = relationship(back_populates="page_categories")
    assignments: Mapped[list["PageCategoryAssignment"]] = relationship(
        back_populates="category", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint(
            "website_property_id", "normalized_name", name="uq_site_category_normalized_name"
        ),
        Index("ix_page_category_site_active", "website_property_id", "is_active"),
    )


class PageCategoryAssignment(Base):
    __tablename__ = "page_category_assignments"

    id: Mapped[int] = mapped_column(primary_key=True)
    site_page_id: Mapped[int] = mapped_column(
        ForeignKey("site_pages.id", ondelete="CASCADE"), index=True
    )
    category_id: Mapped[int] = mapped_column(
        ForeignKey("page_categories.id", ondelete="CASCADE"), index=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    site_page: Mapped[SitePage] = relationship(back_populates="category_assignments")
    category: Mapped[PageCategory] = relationship(back_populates="assignments")

    __table_args__ = (
        UniqueConstraint("site_page_id", "category_id", name="uq_site_page_category"),
    )


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    website_property_id: Mapped[int | None] = mapped_column(
        ForeignKey("website_properties.id", ondelete="CASCADE")
    )
    scan_id: Mapped[int | None] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"))
    site_page_id: Mapped[int | None] = mapped_column(
        ForeignKey("site_pages.id", ondelete="CASCADE")
    )
    body: Mapped[str] = mapped_column(Text)
    is_pinned: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    website_property: Mapped[WebsiteProperty | None] = relationship(back_populates="notes")
    scan: Mapped[Scan | None] = relationship(back_populates="notes")
    site_page: Mapped[SitePage | None] = relationship(back_populates="notes")

    __table_args__ = (
        CheckConstraint(
            "(website_property_id IS NOT NULL AND scan_id IS NULL AND site_page_id IS NULL) OR "
            "(website_property_id IS NULL AND scan_id IS NOT NULL AND site_page_id IS NULL) OR "
            "(website_property_id IS NULL AND scan_id IS NULL AND site_page_id IS NOT NULL)",
            name="ck_note_exactly_one_target",
        ),
        Index("ix_note_site_updated", "website_property_id", "updated_at"),
        Index("ix_note_scan_updated", "scan_id", "updated_at"),
        Index("ix_note_site_page_updated", "site_page_id", "updated_at"),
    )


class UrlSource(Base):
    __tablename__ = "url_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    website_property_id: Mapped[int] = mapped_column(
        ForeignKey("website_properties.id", ondelete="CASCADE"), index=True
    )
    parent_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("url_sources.id", ondelete="CASCADE"), index=True
    )
    root_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("url_sources.id", ondelete="CASCADE"), index=True
    )
    source_type: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(Text)
    normalized_source_url: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    discovery_mode: Mapped[str] = mapped_column(String(64), index=True)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_refresh_status: Mapped[str | None] = mapped_column(String(32), index=True)
    last_refresh_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_refresh_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_successful_refresh_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_error_type: Mapped[str | None] = mapped_column(String(64), index=True)
    last_error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    website_property: Mapped[WebsiteProperty] = relationship(back_populates="url_sources")
    parent_source: Mapped["UrlSource | None"] = relationship(
        remote_side=[id], foreign_keys=[parent_source_id], post_update=True
    )
    root_source: Mapped["UrlSource | None"] = relationship(
        remote_side=[id], foreign_keys=[root_source_id], post_update=True
    )
    entries: Mapped[list["UrlSourceEntry"]] = relationship(
        back_populates="url_source", cascade="all, delete-orphan"
    )
    refreshes: Mapped[list["SourceRefresh"]] = relationship(
        back_populates="url_source", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint(
            "website_property_id",
            "source_type",
            "normalized_source_url",
            name="uq_site_source_type_url",
        ),
    )


class SourceRefresh(Base):
    __tablename__ = "source_refreshes"

    id: Mapped[int] = mapped_column(primary_key=True)
    url_source_id: Mapped[int] = mapped_column(
        ForeignKey("url_sources.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    http_status: Mapped[int | None] = mapped_column(Integer)
    fetched_url: Mapped[str | None] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    response_bytes: Mapped[int] = mapped_column(Integer, default=0)
    content_type: Mapped[str | None] = mapped_column(Text)
    discovered_entry_count: Mapped[int] = mapped_column(Integer, default=0)
    accepted_entry_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_entry_count: Mapped[int] = mapped_column(Integer, default=0)
    child_source_count: Mapped[int] = mapped_column(Integer, default=0)
    entries_added: Mapped[int] = mapped_column(Integer, default=0)
    entries_updated: Mapped[int] = mapped_column(Integer, default=0)
    entries_no_longer_current: Mapped[int] = mapped_column(Integer, default=0)
    error_type: Mapped[str | None] = mapped_column(String(64), index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    warnings_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    sitemap_document_type: Mapped[str | None] = mapped_column(String(32), index=True)
    membership_materialized: Mapped[bool] = mapped_column(default=False, index=True)
    child_refresh_ids_json: Mapped[list[int]] = mapped_column(JSON, default=list)

    url_source: Mapped[UrlSource] = relationship(back_populates="refreshes")
    jobs: Mapped[list["BackgroundJob"]] = relationship(
        back_populates="source_refresh", cascade="all, delete-orphan"
    )
    ai_document_refresh: Mapped["AiDocumentRefresh | None"] = relationship(
        back_populates="source_refresh", cascade="all, delete-orphan", uselist=False
    )
    entry_observations: Mapped[list["SourceEntryObservation"]] = relationship(
        back_populates="source_refresh", cascade="all, delete-orphan"
    )


class SourceEntryObservation(Base):
    """One immutable URL declaration observed in an exact sitemap refresh."""

    __tablename__ = "source_entry_observations"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_refresh_id: Mapped[int] = mapped_column(
        ForeignKey("source_refreshes.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("web_resources.id"), index=True)
    raw_url: Mapped[str] = mapped_column(Text)
    normalized_url: Mapped[str | None] = mapped_column(Text, index=True)
    normalization_version: Mapped[str] = mapped_column(String(64), index=True)
    sitemap_lastmod: Mapped[str | None] = mapped_column(Text)
    sitemap_changefreq: Mapped[str | None] = mapped_column(String(32))
    sitemap_priority: Mapped[str | None] = mapped_column(String(32))
    source_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_state: Mapped[str] = mapped_column(String(32), index=True)
    validation_message: Mapped[str | None] = mapped_column(Text)
    scope_decision: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    source_refresh: Mapped[SourceRefresh] = relationship(back_populates="entry_observations")
    resource: Mapped[WebResource | None] = relationship(back_populates="source_entry_observations")

    __table_args__ = (
        UniqueConstraint(
            "source_refresh_id", "position", name="uq_source_entry_observation_position"
        ),
        Index("ix_source_entry_observation_refresh_resource", "source_refresh_id", "resource_id"),
    )


class BackgroundJob(Base):
    __tablename__ = "background_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_type: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100, index=True)
    scan_id: Mapped[int | None] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), index=True
    )
    source_refresh_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_refreshes.id", ondelete="CASCADE"), index=True
    )
    scan_comparison_id: Mapped[int | None] = mapped_column(
        ForeignKey("scan_comparisons.id", ondelete="CASCADE"), index=True
    )
    performance_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("performance_runs.id", ondelete="CASCADE"), index=True
    )
    accessibility_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("accessibility_runs.id", ondelete="CASCADE"), index=True
    )
    render_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("render_runs.id", ondelete="CASCADE"), index=True
    )
    website_property_id: Mapped[int | None] = mapped_column(
        ForeignKey("website_properties.id", ondelete="SET NULL"), index=True
    )
    dedupe_key: Mapped[str] = mapped_column(String(255), unique=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    progress_version: Mapped[int] = mapped_column(Integer, default=1)
    progress_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    current_operation: Mapped[str | None] = mapped_column(Text)
    progress_current: Mapped[int | None] = mapped_column(Integer)
    progress_total: Mapped[int | None] = mapped_column(Integer)
    progress_unit: Mapped[str | None] = mapped_column(String(64))
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128), index=True)
    lease_token: Mapped[str | None] = mapped_column(String(128))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=1)
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_type: Mapped[str | None] = mapped_column(String(64), index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    error_details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    scan: Mapped[Scan | None] = relationship(back_populates="jobs")
    source_refresh: Mapped[SourceRefresh | None] = relationship(back_populates="jobs")
    performance_run: Mapped["PerformanceRun | None"] = relationship(back_populates="jobs")
    accessibility_run: Mapped["AccessibilityRun | None"] = relationship(back_populates="jobs")
    render_run: Mapped["RenderRun | None"] = relationship(back_populates="jobs")
    website_property: Mapped[WebsiteProperty | None] = relationship()
    events: Mapped[list["JobEvent"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "(scan_id IS NOT NULL AND source_refresh_id IS NULL "
            "AND scan_comparison_id IS NULL AND performance_run_id IS NULL "
            "AND accessibility_run_id IS NULL AND render_run_id IS NULL) OR "
            "(scan_id IS NULL AND source_refresh_id IS NOT NULL "
            "AND scan_comparison_id IS NULL AND performance_run_id IS NULL "
            "AND accessibility_run_id IS NULL AND render_run_id IS NULL) OR "
            "(scan_id IS NULL AND source_refresh_id IS NULL "
            "AND scan_comparison_id IS NOT NULL AND performance_run_id IS NULL "
            "AND accessibility_run_id IS NULL AND render_run_id IS NULL "
            "AND job_type = 'scan_comparison_build') OR "
            "(scan_id IS NULL AND source_refresh_id IS NULL AND scan_comparison_id IS NULL "
            "AND performance_run_id IS NOT NULL AND accessibility_run_id IS NULL "
            "AND render_run_id IS NULL "
            "AND job_type = 'performance_run') OR "
            "(scan_id IS NULL AND source_refresh_id IS NULL AND scan_comparison_id IS NULL "
            "AND performance_run_id IS NULL AND accessibility_run_id IS NOT NULL "
            "AND render_run_id IS NULL "
            "AND job_type = 'accessibility_run') OR "
            "(scan_id IS NULL AND source_refresh_id IS NULL AND scan_comparison_id IS NULL "
            "AND performance_run_id IS NULL AND accessibility_run_id IS NULL "
            "AND render_run_id IS NOT NULL AND job_type = 'render_run') OR "
            "(scan_id IS NULL AND source_refresh_id IS NULL AND scan_comparison_id IS NULL "
            "AND performance_run_id IS NULL AND accessibility_run_id IS NULL "
            "AND render_run_id IS NULL "
            "AND website_property_id IS NOT NULL "
            "AND job_type IN ('category_rule_evaluation', 'structured_content_build', "
            "'finding_evaluation'))",
            name="ck_background_job_one_subject",
        ),
        Index(
            "ix_background_jobs_claim",
            "status",
            "priority",
            "available_at",
            "created_at",
            "id",
        ),
        Index("ix_background_jobs_type_status", "job_type", "status"),
    )


@event.listens_for(BackgroundJob.__table__, "after_create")
def _install_claim_guard(table: Table, connection: Connection, **kwargs: Any) -> None:
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql(CREATE_CLAIM_GUARD_V2)


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("background_jobs.id", ondelete="CASCADE"), index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    level: Mapped[str] = mapped_column(String(16), default="info", index=True)
    message: Mapped[str] = mapped_column(Text)
    data_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    job: Mapped[BackgroundJob] = relationship(back_populates="events")

    __table_args__ = (Index("ix_job_events_job_created", "job_id", "created_at", "id"),)


class WorkerInstance(Base):
    __tablename__ = "worker_instances"

    id: Mapped[int] = mapped_column(primary_key=True)
    worker_id: Mapped[str] = mapped_column(String(128), unique=True)
    hostname: Mapped[str | None] = mapped_column(String(255))
    process_id: Mapped[int | None] = mapped_column(Integer)
    application_version: Mapped[str | None] = mapped_column(String(64))
    concurrency: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="online", index=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class UrlSourceEntry(Base):
    __tablename__ = "url_source_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    url_source_id: Mapped[int] = mapped_column(
        ForeignKey("url_sources.id", ondelete="CASCADE"), index=True
    )
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("web_resources.id"), index=True)
    normalized_url: Mapped[str | None] = mapped_column(Text, index=True)
    raw_url: Mapped[str] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_refresh_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_refreshes.id", ondelete="SET NULL"), index=True
    )
    is_current: Mapped[bool] = mapped_column(default=True, index=True)
    sitemap_lastmod: Mapped[str | None] = mapped_column(Text)
    sitemap_changefreq: Mapped[str | None] = mapped_column(String(32))
    sitemap_priority: Mapped[str | None] = mapped_column(String(32))
    source_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_state: Mapped[str] = mapped_column(String(32), index=True)
    validation_message: Mapped[str | None] = mapped_column(Text)
    scope_decision: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    url_source: Mapped[UrlSource] = relationship(back_populates="entries")
    resource: Mapped[WebResource | None] = relationship(back_populates="source_entries")

    __table_args__ = (
        UniqueConstraint("url_source_id", "normalized_url", name="uq_source_normalized_entry"),
        Index("ix_source_entry_source_current", "url_source_id", "is_current"),
    )


class SiteInventorySuppression(Base):
    __tablename__ = "site_inventory_suppressions"

    id: Mapped[int] = mapped_column(primary_key=True)
    website_property_id: Mapped[int] = mapped_column(
        ForeignKey("website_properties.id", ondelete="CASCADE"), index=True
    )
    target_kind: Mapped[str] = mapped_column(String(32))
    target_value: Mapped[str] = mapped_column(Text)
    normalization_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    website_property: Mapped[WebsiteProperty] = relationship(
        back_populates="inventory_suppressions"
    )

    __table_args__ = (
        CheckConstraint(
            "target_kind IN ('normalized_url', 'raw_url')",
            name="ck_site_inventory_suppression_target_kind",
        ),
        UniqueConstraint(
            "website_property_id",
            "target_kind",
            "target_value",
            name="uq_site_inventory_suppression_target",
        ),
        Index(
            "ix_site_inventory_suppression_lookup",
            "website_property_id",
            "target_kind",
            "target_value",
        ),
    )


class ScanSeed(Base):
    __tablename__ = "scan_seeds"

    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"), index=True)
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("web_resources.id"), index=True)
    normalized_url: Mapped[str | None] = mapped_column(Text, index=True)
    requested_url: Mapped[str] = mapped_column(Text)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    queue_state: Mapped[str] = mapped_column(String(32), index=True)
    scope_decision: Mapped[str] = mapped_column(String(64), index=True)
    exclusion_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    resource: Mapped[WebResource | None] = relationship(back_populates="scan_seeds")
    scan: Mapped[Scan] = relationship(back_populates="seeds")
    origins: Mapped[list["ScanSeedOrigin"]] = relationship(
        back_populates="scan_seed", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("scan_id", "normalized_url", name="uq_scan_seed_url"),)


class ScanSeedOrigin(Base):
    __tablename__ = "scan_seed_origins"

    id: Mapped[int] = mapped_column(primary_key=True)
    scan_seed_id: Mapped[int] = mapped_column(
        ForeignKey("scan_seeds.id", ondelete="CASCADE"), index=True
    )
    origin_type: Mapped[str] = mapped_column(String(32), index=True)
    url_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("url_sources.id", ondelete="SET NULL")
    )
    url_source_entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("url_source_entries.id", ondelete="SET NULL")
    )
    source_refresh_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_refreshes.id", ondelete="SET NULL")
    )
    raw_url: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    scan_seed: Mapped[ScanSeed] = relationship(back_populates="origins")
    url_source: Mapped[UrlSource | None] = relationship()
    url_source_entry: Mapped[UrlSourceEntry | None] = relationship()
    source_refresh: Mapped[SourceRefresh | None] = relationship()
