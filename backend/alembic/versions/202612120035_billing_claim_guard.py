"""Retire the v1 frozen worker claim boundary; require a drained queue."""

import sqlalchemy as sa

from alembic import op
from app.models.assessment_claim import (
    CLAIM_GUARD,
    CLAIM_GUARD_V2,
    CREATE_CLAIM_GUARD,
    CREATE_CLAIM_GUARD_V2,
)

revision = "202612120035"
down_revision = "202612110034"
branch_labels = None
depends_on = None


def _require_drain() -> None:
    pending = op.get_bind().scalar(
        sa.text("""
        SELECT COUNT(*) FROM background_jobs WHERE status IN ('queued','running','cancelling')
        AND json_type(payload_json, '$.public_assessment_policy') IS NOT NULL
    """)
    )
    if pending:
        raise RuntimeError("Drain frozen assessment jobs before changing the worker claim guard")


def upgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        _require_drain()
        op.execute(f"DROP TRIGGER IF EXISTS {CLAIM_GUARD}")
        op.execute(f"DROP TRIGGER IF EXISTS {CLAIM_GUARD_V2}")
        op.execute(CREATE_CLAIM_GUARD_V2)


def downgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        _require_drain()
        op.execute(f"DROP TRIGGER IF EXISTS {CLAIM_GUARD_V2}")
        op.execute(CREATE_CLAIM_GUARD)
