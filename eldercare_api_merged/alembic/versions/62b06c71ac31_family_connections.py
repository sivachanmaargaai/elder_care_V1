"""Add recipient-approved family connections."""
import sqlalchemy as sa
from alembic import op

revision = "62b06c71ac31"
down_revision = "b4a28f01c9d2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "family_connections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("caregiver_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipient_hash", sa.String(64), nullable=False),
        sa.Column("recipient_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("patient_id", sa.Uuid(), sa.ForeignKey("patient_profiles.id", ondelete="CASCADE")),
        sa.Column("code_hash", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested", sa.String(120), nullable=False),
        sa.Column("granted", sa.String(120), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("caregiver_id", "recipient_hash", name="uq_family_recipient"),
        sa.CheckConstraint("status IN ('pending','review','approved','declined','revoked')",
                           name="ck_family_connection_status"),
    )
    op.create_index("ix_family_connections_recipient_hash", "family_connections", ["recipient_hash"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM family_connections)")):
        raise RuntimeError("Retain family connection decisions before removing this table.")
    op.drop_table("family_connections")
