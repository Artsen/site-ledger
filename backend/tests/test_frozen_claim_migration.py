"""SQLite guard upgrade/downgrade with an ordinary historical Scan and a pending frozen job."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from alembic import command
from app.config import get_settings
from app.crawler.public_assessment_scope import LEGACY_BROWSER_VERSION, browser_contract
from app.models import BackgroundJob, Scan
from app.models.assessment_claim import CLAIM_GUARD


def test_frozen_guard_migration_preserves_history_and_requires_drain(tmp_path, monkeypatch):
    path = tmp_path / "claim.db"
    url = "sqlite:///" + path.as_posix()
    monkeypatch.setenv("SCANNER_DATABASE_URL", url)
    get_settings.cache_clear()
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    engine = create_engine(url)
    try:
        command.upgrade(cfg, "202609040033")
        with Session(engine) as db:
            db.add(
                Scan(
                    starting_url="https://fixture.invalid/",
                    scope_config={"max_pages": 1},
                    status="completed",
                )
            )
            db.commit()
        with closing(sqlite3.connect(path)) as db:
            history = db.execute("SELECT * FROM scans WHERE status='completed'").fetchall()
        command.upgrade(cfg, "202612110034")
        with Session(engine) as db:
            scope = {
                "public_assessment_policy": LEGACY_BROWSER_VERSION,
                "public_assessment_contract": browser_contract(LEGACY_BROWSER_VERSION),
            }
            frozen_scan = Scan(
                starting_url="https://fixture.invalid/", status="queued", scope_config=scope
            )
            db.add(frozen_scan)
            db.flush()
            db.add(
                BackgroundJob(
                    scan_id=frozen_scan.id,
                    job_type="scan",
                    dedupe_key="fixture:frozen",
                    status="queued",
                    payload_json={
                        "public_assessment_policy": LEGACY_BROWSER_VERSION,
                        "public_assessment_contract": browser_contract(LEGACY_BROWSER_VERSION),
                    },
                )
            )
            db.commit()
        with pytest.raises(RuntimeError, match="Drain frozen"):
            command.downgrade(cfg, "202609040033")
        with closing(sqlite3.connect(path)) as db:
            guard = "SELECT name FROM sqlite_master WHERE type='trigger' AND name=?"
            assert db.execute(guard, (CLAIM_GUARD,)).fetchone() == (CLAIM_GUARD,)
            db.execute("UPDATE background_jobs SET status='cancelled'")
            db.commit()
        command.downgrade(cfg, "202609040033")
        with closing(sqlite3.connect(path)) as db:
            assert db.execute(guard, (CLAIM_GUARD,)).fetchone() is None
        command.upgrade(cfg, "202612110034")
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT * FROM scans WHERE status='completed'").fetchall() == history
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            (payload,) = db.execute("SELECT payload_json FROM background_jobs").fetchone()
            assert json.loads(payload)["public_assessment_contract"] == browser_contract(
                LEGACY_BROWSER_VERSION
            )
    finally:
        engine.dispose()
        get_settings.cache_clear()
