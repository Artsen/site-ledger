"""Fence frozen assessment job claims at the SQLite write boundary."""

import sqlalchemy as sa

from alembic import op
from app.models.assessment_claim import CLAIM_GUARD, CREATE_CLAIM_GUARD

revision = "202612110034"
down_revision = "202609040033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        op.execute(
            CREATE_CLAIM_GUARD.replace("CREATE TRIGGER ", "CREATE TRIGGER IF NOT EXISTS ", 1)
        )


def downgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        pending = op.get_bind().scalar(
            sa.text("""
            SELECT COUNT(*) FROM background_jobs WHERE status IN ('queued','running','cancelling')
            AND json_type(payload_json, '$.public_assessment_policy') IS NOT NULL
        """)
        )
        if pending:
            raise RuntimeError(
                "Drain frozen assessment jobs before removing the worker claim guard"
            )
        op.execute(f"DROP TRIGGER IF EXISTS {CLAIM_GUARD}")
