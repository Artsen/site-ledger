"""Frozen claims, API receipts and ordinary compatibility using a disposable SQLite DB."""

from copy import deepcopy

import pytest
from sqlalchemy import func, select, text
from test_render_run_api import _client, _site_with_pages
from test_scan_render_authority import _scan_snapshot

from app.api.routes import router as scan_router
from app.crawler.public_assessment_scope import BROWSER_VERSION, browser_contract
from app.models import BackgroundJob, RenderRun, RenderRunTarget, Scan
from app.models.assessment_claim import CLAIM_GUARD_V2
from app.services import background_jobs as jobs
from app.services.render_runs import create_scan_render_run

FIELD = "public_assessment_policy"


def worker():
    return {
        "browser": {
            "engine": "chromium",
            "chromium_installed": True,
            "browser_policy_version": "2",
            "browser_version": "fixture",
            "playwright_version": "fixture",
            "public_assessment": browser_contract(),
        }
    }


def api(db):
    client, _ = _client(db)
    client.app.include_router(scan_router)
    return client


def test_frozen_scan_requires_guard_and_complete_pool(db_session):
    db = db_session
    client = api(db)
    site, _ = _site_with_pages(db)
    payload = dict(
        website_property_id=site.id,
        starting_url=site.base_url,
        scope_config={FIELD: BROWSER_VERSION, "render_mode": "all_eligible"},
    )
    with client:
        caps = client.get("/api/collection/capabilities").json()
        assert caps["public_assessment"] == browser_contract()
        assert caps["public_assessment_worker_claim_guard"] is True
        assert client.post("/api/scans", json=payload).status_code == 409
        jobs.register_worker(db, worker_id="good", concurrency=1, metadata=worker())
        jobs.register_worker(db, worker_id="late", concurrency=1, metadata={})
        assert client.post("/api/scans", json=payload).status_code == 409
        assert db.scalar(select(func.count()).select_from(Scan)) == 0
        jobs.register_worker(db, worker_id="late", concurrency=1, metadata=worker())
        response = client.post("/api/scans", json=payload)
        assert response.status_code == 202, response.text
        assert response.json()["scope_config"][FIELD] == BROWSER_VERSION
        queued = db.scalars(select(BackgroundJob)).one()
        assert queued.payload_json[FIELD] == BROWSER_VERSION
        assert queued.payload_json["public_assessment_contract"] == browser_contract()

        # A pre-upgrade worker can appear after enqueue and use its old generic UPDATE.
        jobs.register_worker(db, worker_id="late", concurrency=1, metadata={})
        statement = text(
            "UPDATE background_jobs SET status='running', worker_id=:worker "
            "WHERE id=:id AND status='queued'"
        )
        assert db.execute(statement, {"id": queued.id, "worker": "late"}).rowcount == 0
        db.commit()
        ordinary = client.post("/api/scans", json=dict(payload, scope_config={}))
        assert ordinary.status_code == 202
        assert (
            FIELD not in ordinary.json()["scope_config"] and FIELD not in ordinary.json()["render"]
        )
        ordinary_claim = jobs.claim_next_job(db, worker_id="late", lease_seconds=60)
        assert ordinary_claim and ordinary_claim.job.scan_id == ordinary.json()["id"]
        frozen_claim = jobs.claim_next_job(db, worker_id="good", lease_seconds=60)
        assert frozen_claim and frozen_claim.job.id == queued.id
        with pytest.raises(ValueError, match="differ"):
            jobs.validate_assessment_job(frozen_claim.job, {})

        db.execute(text(f"DROP TRIGGER {CLAIM_GUARD_V2}"))
        db.commit()
        assert (
            client.get("/api/collection/capabilities").json()[
                "public_assessment_worker_claim_guard"
            ]
            is False
        )
        assert client.post("/api/scans", json=payload).status_code == 409


def test_scan_and_manual_render_cannot_downgrade_or_substitute_policy(db_session):
    db = db_session
    site, resources = _site_with_pages(db)
    site.scope_config = {
        **site.scope_config,
        FIELD: BROWSER_VERSION,
        "public_assessment_contract": browser_contract(),
    }
    db.commit()
    client = api(db)
    jobs.register_worker(db, worker_id="good", concurrency=1, metadata=worker())
    scans = dict(website_property_id=site.id, starting_url=site.base_url)
    url = f"/api/sites/{site.id}/render-runs"
    probe = dict(
        resource_ids=[resources[0].id], trigger="page_workspace", task_probe="keyboard-focus-v1"
    )
    with client:
        assert client.post("/api/scans", json=dict(scans, scope_config={})).status_code == 409
        for marker in (None, "public-assessment-static-v2", "unknown"):
            assert (
                client.post(
                    "/api/scans", json=dict(scans, scope_config={FIELD: marker})
                ).status_code
                == 422
            )
            assert (
                client.post(url, json=dict(probe, configuration={FIELD: marker})).status_code == 422
            )
        assert (
            client.post(
                "/api/scans",
                json=dict(
                    scans, scope_config={FIELD: BROWSER_VERSION, "allow_private_networks": True}
                ),
            ).status_code
            == 422
        )
        response = client.post(url, json=probe)
        assert response.status_code == 202, response.text
        conf = response.json()["configuration_json"]
        assert conf["public_assessment_contract"] == browser_contract()
        assert conf[FIELD] == BROWSER_VERSION and conf["included_path_prefixes"] == ["/0"]
        queued = db.scalars(select(BackgroundJob)).one()
        assert queued.payload_json[FIELD] == BROWSER_VERSION
        assert queued.payload_json["public_assessment_contract"] == browser_contract()
        run = db.get(RenderRun, response.json()["id"])
        jobs.validate_assessment_job(queued, run.configuration_json)
        damaged = deepcopy(run.configuration_json)
        damaged.pop(FIELD)
        with pytest.raises(ValueError, match="differ"):
            jobs.validate_assessment_job(queued, damaged)


def test_scan_render_receipt_uses_owned_frozen_run_and_job(db_session):
    db = db_session
    scan, snapshot, *_ = _scan_snapshot(db)
    scan.scope_config = {
        **scan.scope_config,
        FIELD: BROWSER_VERSION,
        "public_assessment_contract": browser_contract(),
        "render_mode": "all_eligible",
    }
    db.commit()
    jobs.register_worker(db, worker_id="good", concurrency=1, metadata=worker())
    run = create_scan_render_run(db, scan, [snapshot])
    queued = jobs.enqueue_render_run_job(db, run)
    db.commit()
    assert run.configuration_json[FIELD] == BROWSER_VERSION
    assert queued.payload_json["public_assessment_contract"] == browser_contract()
    with api(db) as client:
        summary = client.get(f"/api/scans/{scan.id}").json()["render"]
    assert summary["render_run_id"] == run.id
    assert (
        summary[FIELD] == BROWSER_VERSION
        and summary["public_assessment_contract"] == browser_contract()
    )


def test_rerender_after_site_adopts_policy_keeps_original_readable(db_session):
    db = db_session
    site, resources = _site_with_pages(db)
    jobs.register_worker(db, worker_id="good", concurrency=1, metadata=worker())
    with api(db) as client:
        url = f"/api/sites/{site.id}/render-runs"
        manual = {"resource_ids": [resources[0].id]}
        original = client.post(url, json=manual).json()
        original_id = original["id"]
        target_id = db.scalar(
            select(RenderRunTarget.id).where(RenderRunTarget.render_run_id == original_id)
        )
        run = db.get(RenderRun, original_id)
        run.status = "completed"
        db.scalars(select(BackgroundJob)).one().status = "completed"
        site.scope_config = {
            **site.scope_config,
            FIELD: BROWSER_VERSION,
            "public_assessment_contract": browser_contract(),
        }
        db.commit()
        all_jobs = select(func.count()).select_from(BackgroundJob)
        assert db.scalar(all_jobs) == 1
        rejected = client.post(f"{url}/{original_id}/rerender", json={"target_ids": [target_id]})
        assert rejected.status_code == 422 and "frozen Site" in rejected.json()["detail"]
        assert db.scalar(all_jobs) == 1
        saved = client.get(f"{url}/{original_id}").json()
        assert (
            saved["configuration_json"] == original["configuration_json"]
            and saved["status"] == "completed"
        )

        # A newly selected manual Run and its rerender both inherit the protected Site.
        fresh = client.post(url, json=manual).json()
        fresh_target = db.scalar(
            select(RenderRunTarget.id).where(RenderRunTarget.render_run_id == fresh["id"])
        )
        approved = client.post(f"{url}/{fresh['id']}/rerender", json={"target_ids": [fresh_target]})
        assert approved.status_code == 202, approved.text
        assert (
            approved.json()["configuration_json"]["public_assessment_contract"]
            == browser_contract()
        )


def test_worker_refuses_private_destinations_in_frozen_job_configuration():
    markers = {FIELD: BROWSER_VERSION, "public_assessment_contract": browser_contract()}
    job = BackgroundJob(payload_json=markers)
    with pytest.raises(ValueError, match="public destinations"):
        jobs.validate_assessment_job(job, {**markers, "allow_private_networks": True})
