"""Full application gate: real persisted HTML, read-only projection, restricted source denial."""

from datetime import UTC, datetime

from app.api.routes import router
from app.models import BackgroundJob, ResourceSnapshot, Scan
from app.storage.content_store import LocalContentStore
from test_render_run_api import _client, _site_with_pages


def test_snapshot_object_projection_reads_exact_blob_and_rejects_restricted_source(
    db_session, tmp_path, monkeypatch
):
    site, resources = _site_with_pages(db_session, count=1)
    url = resources[0].normalized_url
    scan = Scan(
        website_property_id=site.id,
        starting_url=site.base_url,
        status="completed",
        scope_config={},
    )
    db_session.add(scan)
    db_session.flush()
    store = LocalContentStore(tmp_path / "html")
    raw = (
        b'<html><head><meta name="generator" content="WordPress 6.8"></head>'
        b'<body class="page page-id-42 wp-theme-Divi"></body></html>'
    )
    blob = store.put_html(db_session, raw, "text/html", "utf-8")
    snapshot = ResourceSnapshot(
        scan_id=scan.id,
        resource_id=resources[0].id,
        requested_url=url,
        final_url=url,
        crawl_depth=0,
        http_status=200,
        fetch_state="fetched",
        representation_kind="html_page",
        encoding="utf-8",
        fetched_at=datetime.now(UTC),
        html_blob_id=blob.id,
        raw_html_sha256=blob.sha256,
    )
    db_session.add(snapshot)
    db_session.commit()
    ident = snapshot.id
    client, _ = _client(db_session)
    client.app.include_router(router)
    client.app.state.content_store = store
    before = db_session.query(BackgroundJob).count()
    with client:
        response = client.get(f"/api/snapshots/{ident}/wordpress-objects")
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["source"]["raw_sha256"] == blob.sha256
        assert result["source"]["snapshot_id"] == ident
        assert result["primary_candidates"] == [{"kind": "page", "value": 42}]
        assert client.get(f"/api/snapshots/{ident}/wordpress-objects").json() == result
        # A historical source that is now restricted must not be reopened
        # for this public projection, even though its blob still exists.
        snapshot.requested_url = site.base_url + "pay-a-bill/"
        snapshot.final_url = snapshot.requested_url
        db_session.commit()

        def unexpected_read(_blob):
            raise AssertionError("Restricted source blob must not be read")

        monkeypatch.setattr(store, "get", unexpected_read)
        denied = client.get(f"/api/snapshots/{ident}/wordpress-objects")
        assert denied.status_code == 409
    assert db_session.query(BackgroundJob).count() == before
    assert store.exists(blob)
