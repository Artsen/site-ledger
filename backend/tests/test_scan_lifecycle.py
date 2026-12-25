from pathlib import Path

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.models import ContentBlob, ResourceOccurrence, ResourceSnapshot, Scan, WebResource
from app.services.scan_deletion import delete_scan, preview_scan_deletion
from app.services.scan_queries import (
    list_scan_history,
    list_scan_pages,
    list_snapshot_inbound_links,
    list_snapshot_outgoing_links,
)
from app.storage.content_store import LocalContentStore


def test_scan_specific_inbound_counts_and_query_count(db_session: Session) -> None:
    scan_a, scan_b, target_resource = _two_scan_graph(db_session)
    queries: list[str] = []

    def before_cursor_execute(*args) -> None:
        queries.append(str(args[2]))

    event.listen(db_session.bind, "before_cursor_execute", before_cursor_execute)
    try:
        result = list_scan_pages(
            db_session,
            scan_a.id,
            search=None,
            status=None,
            host=None,
            path_prefix=None,
            depth=None,
            min_depth=None,
            max_depth=None,
            error_state="any",
            sort="requested_url",
            direction="asc",
            limit=50,
            offset=0,
        )
    finally:
        event.remove(db_session.bind, "before_cursor_execute", before_cursor_execute)

    target = next(page for page in result.items if page.resource_id == target_resource.id)
    assert target.inbound_occurrence_count == 4
    assert target.inbound_source_page_count == 3
    assert "scan-b-source" not in (target.discovery_source or "")
    assert len(queries) <= 2

    scan_b_result = list_scan_pages(
        db_session,
        scan_b.id,
        search=None,
        status=None,
        host=None,
        path_prefix=None,
        depth=None,
        min_depth=None,
        max_depth=None,
        error_state="any",
        sort="requested_url",
        direction="asc",
        limit=50,
        offset=0,
    )
    scan_b_target = next(
        page for page in scan_b_result.items if page.resource_id == target_resource.id
    )
    assert scan_b_target.inbound_occurrence_count == 1
    assert scan_b_target.inbound_source_page_count == 1


def test_inbound_links_are_scan_specific_paginated_and_summarized(db_session: Session) -> None:
    scan_a, _, target_resource = _two_scan_graph(db_session)
    target = (
        db_session.query(ResourceSnapshot)
        .filter_by(scan_id=scan_a.id, resource_id=target_resource.id)
        .one()
    )

    result = list_snapshot_inbound_links(
        db_session,
        snapshot_id=target.id,
        search="Alpha",
        scope_decision=None,
        source_status=None,
        rel=None,
        limit=10,
        offset=0,
    )

    assert result is not None
    assert result.total == 2
    assert result.summary.total_occurrences == 2
    assert result.summary.unique_source_pages == 1
    assert result.summary.unique_anchor_texts == 2
    assert result.summary.nofollow_occurrences == 1
    assert result.summary.self_link_occurrences == 0
    assert all(item.source_page_title == "Alpha source" for item in result.items)

    self_result = list_snapshot_inbound_links(
        db_session,
        snapshot_id=target.id,
        search="Self",
        scope_decision=None,
        source_status=None,
        rel=None,
        limit=10,
        offset=0,
    )
    assert self_result is not None
    assert self_result.summary.self_link_occurrences == 1
    assert self_result.items[0].is_self_link is True


def test_link_role_filters_counts_and_duplicate_occurrences_are_preserved(
    db_session: Session,
) -> None:
    scan, _, target_resource = _two_scan_graph(db_session)
    target = (
        db_session.query(ResourceSnapshot)
        .filter_by(scan_id=scan.id, resource_id=target_resource.id)
        .one()
    )
    occurrences = list(
        db_session.scalars(
            db_session.query(ResourceOccurrence)
            .join(ResourceSnapshot)
            .filter(ResourceSnapshot.scan_id == scan.id)
            .statement
        )
    )
    role_values = ["navigation", "footer", "navigation", None]
    for occurrence, role in zip(occurrences, role_values, strict=True):
        occurrence.link_role = role
        occurrence.link_role_rule = f"test_{role}" if role else None
    db_session.commit()

    navigation = list_snapshot_inbound_links(
        db_session,
        snapshot_id=target.id,
        search=None,
        scope_decision=None,
        source_status=None,
        rel=None,
        link_role="navigation",
        limit=10,
        offset=0,
    )
    legacy = list_snapshot_inbound_links(
        db_session,
        snapshot_id=target.id,
        search=None,
        scope_decision=None,
        source_status=None,
        rel=None,
        link_role="legacy_unclassified",
        limit=10,
        offset=0,
    )
    assert navigation is not None and navigation.total == 2
    assert navigation.summary.role_counts == {"navigation": 2}
    assert all(item.link_role_label == "Navigation" for item in navigation.items)
    assert all(item.scope_decision == "crawlable" for item in navigation.items)
    assert legacy is not None and legacy.total == 1
    assert legacy.items[0].link_role_label == "Unclassified legacy link"

    source_snapshot_id = navigation.items[0].source_snapshot_id
    queries: list[str] = []

    def before_cursor_execute(*args) -> None:
        queries.append(str(args[2]))

    event.listen(db_session.bind, "before_cursor_execute", before_cursor_execute)
    try:
        outgoing = list_snapshot_outgoing_links(
            db_session,
            source_snapshot_id,
            link_role="navigation",
            limit=1,
            offset=0,
        )
    finally:
        event.remove(db_session.bind, "before_cursor_execute", before_cursor_execute)

    assert outgoing is not None and outgoing.total >= 1
    assert outgoing.items[0].link_role_rule == "test_navigation"
    assert outgoing.summary.role_counts == {"navigation": outgoing.total}
    assert len(queries) <= 6


def test_deleting_scan_preserves_other_scan_counts_and_shared_blobs(
    db_session: Session, tmp_path: Path
) -> None:
    scan_a, scan_b, target_resource = _two_scan_graph(db_session)
    scan_a_only_resource = (
        db_session.query(WebResource)
        .filter_by(normalized_url="https://example.com/scan-a-source")
        .one()
    )
    store = LocalContentStore(tmp_path)
    shared_blob = store.put_html(db_session, b"<html>shared</html>", "text/html", "utf-8")
    unique_blob = store.put_html(db_session, b"<html>unique</html>", "text/html", "utf-8")
    scan_a_snapshot = (
        db_session.query(ResourceSnapshot)
        .filter(
            ResourceSnapshot.scan_id == scan_a.id,
            ResourceSnapshot.resource_id != target_resource.id,
        )
        .first()
    )
    scan_b_snapshot = db_session.query(ResourceSnapshot).filter_by(scan_id=scan_b.id).first()
    assert scan_a_snapshot is not None
    assert scan_b_snapshot is not None
    scan_a_snapshot.html_blob_id = shared_blob.id
    scan_b_snapshot.html_blob_id = shared_blob.id
    target_snapshot = (
        db_session.query(ResourceSnapshot)
        .filter_by(scan_id=scan_a.id, resource_id=target_resource.id)
        .one()
    )
    target_snapshot.html_blob_id = unique_blob.id
    db_session.commit()

    preview = preview_scan_deletion(db_session, scan_a.id)
    assert preview is not None
    assert preview.can_delete is True
    assert preview.html_blobs_referenced == 2
    assert preview.html_blobs_deleted == 1
    assert preview.exclusive_html_blobs == 1
    assert preview.shared_html_blobs == 1
    assert preview.unique_resources == 3

    result = delete_scan(db_session, scan_a.id, store)
    assert result is not None
    assert result.html_blobs_deleted == 1
    assert result.html_blob_records_deleted == 1
    assert result.html_blob_files_deleted == 1
    assert result.resources_deleted == 1
    assert result.warnings == []
    assert db_session.get(ContentBlob, shared_blob.id) is not None
    assert db_session.get(ContentBlob, unique_blob.id) is None
    assert (tmp_path / shared_blob.storage_key).exists()
    assert not (tmp_path / unique_blob.storage_key).exists()
    assert db_session.get(WebResource, scan_a_only_resource.id) is None
    assert db_session.get(WebResource, target_resource.id) is not None

    scan_b_result = list_scan_pages(
        db_session,
        scan_b.id,
        search=None,
        status=None,
        host=None,
        path_prefix=None,
        depth=None,
        min_depth=None,
        max_depth=None,
        error_state="any",
        sort="requested_url",
        direction="asc",
        limit=50,
        offset=0,
    )
    scan_b_target = next(
        page for page in scan_b_result.items if page.resource_id == target_resource.id
    )
    assert scan_b_target.inbound_occurrence_count == 1
    assert scan_b_target.inbound_source_page_count == 1


def test_running_scan_cannot_be_deleted(db_session: Session, tmp_path: Path) -> None:
    scan = Scan(starting_url="https://example.com/", status="running", scope_config={})
    db_session.add(scan)
    db_session.commit()

    preview = preview_scan_deletion(db_session, scan.id)
    assert preview is not None
    assert preview.can_delete is False

    try:
        delete_scan(db_session, scan.id, LocalContentStore(tmp_path))
    except ValueError as exc:
        assert "must finish or be cancelled" in str(exc)
    else:
        raise AssertionError("running scan delete should fail")


def test_scan_history_filters_and_sorts_server_side(db_session: Session) -> None:
    completed = _scan(db_session, "https://alpha.example/")
    failed = _scan(db_session, "https://beta.example/")
    failed.status = "failed"
    db_session.commit()

    result = list_scan_history(
        db_session,
        search="beta",
        status="failed",
        sort="starting_url",
        direction="asc",
        limit=10,
        offset=0,
    )

    assert result.total == 1
    assert result.items[0].id == failed.id
    assert completed.id != failed.id


def test_inbound_links_filters_pagination_empty_and_missing_snapshot(db_session: Session) -> None:
    scan_a, _, target_resource = _two_scan_graph(db_session)
    target = (
        db_session.query(ResourceSnapshot)
        .filter_by(scan_id=scan_a.id, resource_id=target_resource.id)
        .one()
    )

    filtered = list_snapshot_inbound_links(
        db_session,
        snapshot_id=target.id,
        search=None,
        scope_decision="crawlable",
        source_status=200,
        rel="nofollow",
        limit=1,
        offset=0,
    )
    assert filtered is not None
    assert filtered.total == 1
    assert filtered.items[0].rel == "nofollow"
    assert filtered.items[0].source_resource_id is not None
    assert filtered.items[0].discovered_at is not None

    empty = list_snapshot_inbound_links(
        db_session,
        snapshot_id=target.id,
        search="does-not-match",
        scope_decision=None,
        source_status=None,
        rel=None,
        limit=10,
        offset=0,
    )
    assert empty is not None
    assert empty.total == 0
    assert empty.items == []

    assert (
        list_snapshot_inbound_links(
            db_session,
            snapshot_id=999999,
            search=None,
            scope_decision=None,
            source_status=None,
            rel=None,
            limit=10,
            offset=0,
        )
        is None
    )


def test_terminal_statuses_can_be_deleted_and_missing_blob_warns(
    db_session: Session, tmp_path: Path
) -> None:
    for status in ["completed_with_errors", "failed", "cancelled", "interrupted"]:
        scan = _scan(db_session, f"https://{status}.example/")
        scan.status = status
        resource = _resource(db_session, f"https://{status}.example/page", "/page")
        snapshot = _snapshot(db_session, scan, resource, f"https://{status}.example/page", status)
        store = LocalContentStore(tmp_path / status)
        blob = store.put_html(db_session, f"<html>{status}</html>".encode(), "text/html", "utf-8")
        snapshot.html_blob_id = blob.id
        db_session.commit()
        (tmp_path / status / blob.storage_key).unlink()

        result = delete_scan(db_session, scan.id, store)

        assert result is not None
        assert result.deleted_scan_id == scan.id
        assert result.html_blob_files_deleted == 0
        assert result.warnings
        assert db_session.get(Scan, scan.id) is None


def _two_scan_graph(db_session: Session) -> tuple[Scan, Scan, WebResource]:
    target = _resource(db_session, "https://example.com/target", "/target")
    source_a = _resource(db_session, "https://example.com/scan-a-source", "/scan-a-source")
    source_b = _resource(db_session, "https://example.com/scan-b-source", "/scan-b-source")
    scan_a = _scan(db_session, "https://example.com/")
    scan_b = _scan(db_session, "https://example.com/")
    target_a = _snapshot(db_session, scan_a, target, "https://example.com/target", "Target A")
    source_a_snapshot = _snapshot(
        db_session, scan_a, source_a, "https://example.com/scan-a-source", "Alpha source"
    )
    source_b_snapshot = _snapshot(
        db_session, scan_a, source_b, "https://example.com/scan-a-source-2", "Beta source"
    )
    _snapshot(db_session, scan_b, target, "https://example.com/target", "Target B")
    scan_b_source = _snapshot(
        db_session, scan_b, source_b, "https://example.com/scan-b-source", "Scan B source"
    )
    _occurrence(db_session, source_a_snapshot, target, "Alpha primary", rel="nofollow")
    _occurrence(db_session, source_a_snapshot, target, "Alpha duplicate")
    _occurrence(db_session, source_b_snapshot, target, "Beta")
    _occurrence(db_session, target_a, target, "Self")
    _occurrence(db_session, scan_b_source, target, "Other scan")
    db_session.commit()
    return scan_a, scan_b, target


def _scan(db_session: Session, starting_url: str) -> Scan:
    scan = Scan(
        starting_url=starting_url,
        status="completed",
        scope_config={},
        discovered_count=1,
        fetched_count=1,
        failed_count=0,
        skipped_count=0,
        queued_count=0,
    )
    db_session.add(scan)
    db_session.flush()
    return scan


def _resource(db_session: Session, normalized_url: str, path: str) -> WebResource:
    resource = WebResource(
        resource_type="page",
        normalized_url=normalized_url,
        scheme="https",
        host="example.com",
        port=None,
        path=path,
        query="",
    )
    db_session.add(resource)
    db_session.flush()
    return resource


def _snapshot(
    db_session: Session,
    scan: Scan,
    resource: WebResource,
    requested_url: str,
    title: str,
) -> ResourceSnapshot:
    snapshot = ResourceSnapshot(
        scan_id=scan.id,
        resource_id=resource.id,
        requested_url=requested_url,
        final_url=requested_url,
        http_status=200,
        content_type="text/html",
        encoding="utf-8",
        crawl_depth=1,
        response_headers={},
        redirect_chain=[],
        page_title=title,
        parsed_head_json={},
        fetch_state="fetched",
    )
    db_session.add(snapshot)
    db_session.flush()
    return snapshot


def _occurrence(
    db_session: Session,
    source: ResourceSnapshot,
    target: WebResource,
    anchor: str,
    rel: str | None = None,
) -> None:
    db_session.add(
        ResourceOccurrence(
            source_snapshot_id=source.id,
            raw_href="/target",
            resolved_url="https://example.com/target",
            normalized_target_url=target.normalized_url,
            target_resource_id=target.id,
            anchor_text=anchor,
            rel=rel,
            dom_path="html > body > a",
            in_scope=True,
            scope_decision="crawlable",
        )
    )


def _enable_sqlite_foreign_keys(db_session: Session) -> None:
    db_session.execute(text("PRAGMA foreign_keys=ON"))


def _assert_foreign_keys_clean(db_session: Session) -> None:
    violations = db_session.execute(text("PRAGMA foreign_key_check")).fetchall()
    assert violations == []


def test_delete_last_scan_after_page_delete_preserves_finding_and_page_identity(
    db_session: Session, tmp_path: Path
) -> None:
    from app.models import Finding, SitePage, WebsiteProperty
    from app.schemas.page_workspaces import BulkPageDelete
    from app.services.finding_evaluations import create_evaluation, execute_evaluation
    from app.services.site_pages import bulk_delete_pages

    _enable_sqlite_foreign_keys(db_session)
    site = WebsiteProperty(
        name="Example Site",
        base_url="https://example.com/",
        normalized_base_url="https://example.com/",
        group_key="Other",
        platform_key="Other",
        ownership_key="Unknown",
        scope_config={},
    )
    db_session.add(site)
    db_session.flush()

    scan = Scan(
        website_property_id=site.id,
        starting_url="https://example.com/",
        status="completed",
        scope_config={},
        discovered_count=1,
        fetched_count=1,
        failed_count=0,
        skipped_count=0,
        queued_count=0,
    )
    db_session.add(scan)
    db_session.flush()

    resource = _resource(db_session, "https://example.com/missing", "/missing")
    snapshot = ResourceSnapshot(
        scan_id=scan.id,
        resource_id=resource.id,
        requested_url="https://example.com/missing",
        final_url="https://example.com/missing",
        http_status=404,
        content_type="text/html",
        encoding="utf-8",
        crawl_depth=0,
        response_headers={},
        redirect_chain=[],
        page_title="Not Found",
        parsed_head_json={},
        fetch_state="fetched",
    )
    db_session.add(snapshot)
    site_page = SitePage(
        website_property_id=site.id,
        resource_id=resource.id,
    )
    db_session.add(site_page)
    db_session.commit()

    evaluation, _ = create_evaluation(db_session, site.id)
    execute_evaluation(db_session, evaluation.id)
    findings_before = list(
        db_session.scalars(select(Finding).where(Finding.web_resource_id == resource.id))
    )
    assert len(findings_before) >= 1

    bulk_delete_pages(db_session, site.id, BulkPageDelete(resource_ids=[resource.id]))

    preview = preview_scan_deletion(db_session, scan.id)
    assert preview is not None
    assert preview.can_delete is True

    result = delete_scan(db_session, scan.id, LocalContentStore(tmp_path / "html"))
    assert result is not None
    assert result.snapshots_deleted == preview.snapshots
    assert db_session.get(Scan, scan.id) is None
    assert db_session.get(WebResource, resource.id) is not None
    findings_after = list(
        db_session.scalars(select(Finding).where(Finding.web_resource_id == resource.id))
    )
    assert len(findings_after) == len(findings_before)
    _assert_foreign_keys_clean(db_session)


def test_delete_last_scan_preserves_collection_plan_target_and_reclaims_unreferenced(
    db_session: Session, tmp_path: Path
) -> None:
    from app.models import CollectionPlan, CollectionPlanTarget, WebsiteProperty

    _enable_sqlite_foreign_keys(db_session)
    site = WebsiteProperty(
        name="Plan Site",
        base_url="https://example.com/",
        normalized_base_url="https://example.com/",
        group_key="Other",
        platform_key="Other",
        ownership_key="Unknown",
        scope_config={},
    )
    db_session.add(site)
    db_session.flush()

    scan = Scan(
        website_property_id=site.id,
        starting_url="https://example.com/",
        status="completed",
        scope_config={},
        discovered_count=2,
        fetched_count=2,
        failed_count=0,
        skipped_count=0,
        queued_count=0,
    )
    db_session.add(scan)
    db_session.flush()

    retained = _resource(db_session, "https://example.com/planned", "/planned")
    reclaimable = _resource(db_session, "https://example.com/ephemeral", "/ephemeral")
    _snapshot(db_session, scan, retained, "https://example.com/planned", "Planned")
    _snapshot(db_session, scan, reclaimable, "https://example.com/ephemeral", "Ephemeral")

    plan = CollectionPlan(
        website_property_id=site.id,
        planner_version="collection-planner-v1",
        evidence_domain="render",
        target_mode="missing_current",
        context_identity="desktop:1440x900",
        context_json={},
        active_page_count=1,
        active_page_universe_sha256="d" * 64,
        eligible_count=1,
        covered_count_at_creation=0,
        in_flight_count_at_creation=0,
        ineligible_count_at_creation=0,
        target_count=1,
        batch_size=1,
        batch_count=1,
        target_selection_sha256="e" * 64,
    )
    db_session.add(plan)
    db_session.flush()
    db_session.add(
        CollectionPlanTarget(
            collection_plan_id=plan.id,
            position=1,
            web_resource_id=retained.id,
            requested_url="https://example.com/planned",
            selection_reason="missing",
        )
    )
    db_session.commit()

    result = delete_scan(db_session, scan.id, LocalContentStore(tmp_path / "html"))
    assert result is not None
    assert db_session.get(WebResource, retained.id) is not None
    assert db_session.get(WebResource, reclaimable.id) is None
    _assert_foreign_keys_clean(db_session)


def test_web_resource_reference_columns_covers_durable_owners() -> None:
    from app.services.scan_deletion import _web_resource_reference_columns

    covered = {f"{col.table.name}.{col.name}" for col in _web_resource_reference_columns()}
    expected = {
        "findings.web_resource_id",
        "collection_plan_targets.web_resource_id",
        "accessibility_observations.web_resource_id",
        "performance_observations.web_resource_id",
        "rendered_observations.web_resource_id",
        "source_entry_observations.resource_id",
        "url_identity_migration_mappings.new_resource_id",
        "web_resource_aliases.target_resource_id",
    }
    assert expected.issubset(covered)
