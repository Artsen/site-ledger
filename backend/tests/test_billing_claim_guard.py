"""Actual SQLite trigger regression independent of worker application imports."""

import json
import sqlite3
from contextlib import closing

from app.crawler.public_assessment_scope import LEGACY_BROWSER_VERSION, browser_contract
from app.models.assessment_claim import CREATE_CLAIM_GUARD, CREATE_CLAIM_GUARD_V2


def metadata(contract):
    return {
        "browser": {
            "public_assessment": contract,
            "engine": "chromium",
            "chromium_installed": True,
            "browser_policy_version": "2",
            "browser_version": "fixture",
            "playwright_version": "fixture",
        }
    }


def payload(contract):
    return {"public_assessment_policy": contract["version"], "public_assessment_contract": contract}


def test_guard_refuses_old_worker_and_policy_and_preserves_completed_rows():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE background_jobs(
            id INTEGER PRIMARY KEY, status TEXT, worker_id TEXT, payload_json TEXT
        );
        CREATE TABLE worker_instances(
            worker_id TEXT PRIMARY KEY, status TEXT, concurrency INTEGER, metadata_json TEXT
        );
        """)
        old, new = browser_contract(LEGACY_BROWSER_VERSION), browser_contract()
        for name, contract in (("old", old), ("new", new), ("extra", dict(new, extra=True))):
            db.execute(
                "INSERT INTO worker_instances VALUES (?, 'online', 1, ?)",
                (name, json.dumps(metadata(contract))),
            )
        db.executescript(CREATE_CLAIM_GUARD)
        db.execute(
            "INSERT INTO background_jobs VALUES (1,'completed','old',?)",
            (json.dumps(payload(old)),),
        )
        before = db.execute("SELECT * FROM background_jobs WHERE id=1").fetchone()
        db.executescript("DROP TRIGGER frozen_assessment_worker_v1;" + CREATE_CLAIM_GUARD_V2)
        cases = [
            ("old", payload(old), 0),
            ("old", payload(new), 0),
            ("new", payload(old), 0),
            ("new", payload(new), 1),
            ("new", payload(dict(new, extra=True)), 0),
            ("extra", payload(dict(new, extra=True)), 0),
            ("old", {}, 1),
        ]
        for i, (worker, body, expected) in enumerate(cases, 2):
            db.execute(
                "INSERT INTO background_jobs VALUES (?,'queued',NULL,?)", (i, json.dumps(body))
            )
            count = db.execute(
                "UPDATE background_jobs SET status='running',worker_id=? WHERE id=?", (worker, i)
            ).rowcount
            assert count == expected, (worker, body, count)
        assert db.execute("SELECT * FROM background_jobs WHERE id=1").fetchone() == before
