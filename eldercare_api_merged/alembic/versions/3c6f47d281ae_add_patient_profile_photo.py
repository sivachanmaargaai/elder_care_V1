"""Add optional private photo to each patient profile."""

from alembic import op
import sqlalchemy as sa

revision = "3c6f47d281ae"
down_revision = "da8e02c4f623"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("patient_profiles", sa.Column("photo", sa.LargeBinary(), nullable=True))


def downgrade():
    op.drop_column("patient_profiles", "photo")
