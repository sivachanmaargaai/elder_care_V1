"""Add one protected sandbox identity per patient profile."""
from alembic import op
import sqlalchemy as sa

revision = "b4a28f01c9d2"
down_revision = "7a9f3e21b4c0"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("patient_profiles", sa.Column("abha_sbx_fingerprint", sa.String(64)))
    op.add_column("patient_profiles", sa.Column("abha_sbx_ciphertext", sa.LargeBinary()))
    op.add_column("patient_profiles", sa.Column("abha_sbx_linked_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_patient_abha_sbx_address", "patient_profiles",
                                ["abha_sbx_fingerprint"])
    op.create_check_constraint(
        "ck_patient_abha_sbx_complete", "patient_profiles",
        "num_nonnulls(abha_sbx_fingerprint, abha_sbx_ciphertext, abha_sbx_linked_at) IN (0, 3)",
    )


def downgrade():
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE patient_profiles IN ACCESS EXCLUSIVE MODE"))
    if connection.scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM patient_profiles WHERE abha_sbx_linked_at IS NOT NULL)"
    )):
        raise RuntimeError("Downgrade refused while sandbox links exist.")
    op.drop_constraint("ck_patient_abha_sbx_complete", "patient_profiles", type_="check")
    op.drop_constraint("uq_patient_abha_sbx_address", "patient_profiles", type_="unique")
    for column in ("abha_sbx_linked_at", "abha_sbx_ciphertext", "abha_sbx_fingerprint"):
        op.drop_column("patient_profiles", column)
