"""Application acceptance for the local retained technology projection."""

from datetime import UTC, datetime

from app.api.technology_routes import router
from app.models import (
    BackgroundJob,
    RenderedNetworkEntry,
    RenderRun,
    RenderRunTarget,
    ResourceSnapshot,
    Scan,
)
from app.storage.content_store import LocalContentStore
from test_render_run_api import _client, _completed_observation, _site_with_pages


def test_bound_technology_projection_ignores_later_render_and_rejects_billing(
    db_session, tmp_path, monkeypatch
):
    site, resources = _site_with_pages(db_session, count=1)
    resource = resources[0]
    url = resource.normalized_url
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
        b'<body class="wp-theme-Divi"></body></html>'
    )
    blob = store.put_html(db_session, raw, "text/html", "utf-8")
    snapshot = ResourceSnapshot(
        scan_id=scan.id,
        resource_id=resource.id,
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
    db_session.flush()
    run = RenderRun(
        website_property_id=site.id, source_scan_id=scan.id, trigger="scan",
        status="completed", configuration_json={}, target_count=1,
    )
    db_session.add(run)
    db_session.flush()
    target = RenderRunTarget(
        render_run_id=run.id, source_snapshot_id=snapshot.id,
        web_resource_id=resource.id, requested_url=url, position=0,
    )
    db_session.add(target)
    db_session.flush()
    obs = _completed_observation(target)
    obs.snapshot_id = snapshot.id
    obs.network_entry_count = 2
    obs.load_event_reached = True
    obs.blocked_request_count = 1
    db_session.add(obs)
    db_session.flush()
    first = RenderedNetworkEntry(
        rendered_observation_id=obs.id, sequence=1, request_key="a"*64,
        redacted_url=site.base_url+"wp-content/plugins/business-reviews-bundle/avatar.png",
        url_sha256="b"*64, method="GET", resource_type="image",
        response_status=200, blocked_by_policy=False,
    )
    blocked = RenderedNetworkEntry(
        rendered_observation_id=obs.id, sequence=2, request_key="c"*64,
        redacted_url=site.base_url+"wp-content/plugins/blocked-only/a.js",
        url_sha256="d"*64, method="GET", resource_type="script",
        blocked_by_policy=True,
    )
    db_session.add_all([first, blocked])
    db_session.commit()
    ident = snapshot.id
    client, _ = _client(db_session)
    client.app.include_router(router)
    client.app.state.content_store = store
    before = db_session.query(BackgroundJob).count()
    with client:
        path = f"/api/snapshots/{ident}/technology-observations"
        response = client.get(path)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["source"]["raw_sha256"] == blob.sha256
        assert result["source"]["browser"]["observation_id"] == obs.id
        assert result["coverage"]["network"] == "partial"
        tech = {item["identity"]: item for item in result["technologies"]}
        assert tech["plugins/business-reviews-bundle"]["evidence"][0]["network_entry_id"] == first.id
        assert tech["plugins/blocked-only"]["evidence"][0]["state"] == "blocked"
        assert client.get(path).json() == result

        # A separate later rerender must not become the source for this snapshot.
        later = RenderRun(
            website_property_id=site.id, source_render_run_id=run.id, trigger="rerender",
            status="completed", configuration_json={}, target_count=1,
        )
        db_session.add(later)
        db_session.flush()
        later_target = RenderRunTarget(
            render_run_id=later.id, source_snapshot_id=snapshot.id,
            web_resource_id=resource.id, requested_url=url, position=0,
        )
        db_session.add(later_target)
        db_session.flush()
        later_obs = _completed_observation(later_target)
        later_obs.snapshot_id = snapshot.id
        db_session.add(later_obs)
        db_session.commit()
        assert client.get(path).json() == result

        snapshot.requested_url = site.base_url + "pay-a-bill/"
        snapshot.final_url = snapshot.requested_url
        db_session.commit()

        def unexpected_read(_blob):
            raise AssertionError("Restricted source must not be reopened")

        monkeypatch.setattr(store, "get", unexpected_read)
        assert client.get(path).status_code == 409
    assert db_session.query(BackgroundJob).count() == before
    assert store.exists(blob)
