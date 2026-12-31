"""Add Care tab tables (medicines, appointments, tasks, contacts, safety, history)."""

from alembic import op
import sqlalchemy as sa

revision = "7a9f3e21b4c0"
down_revision = "3c6f47d281ae"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "care_medicines",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "patient_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("patient_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("dosage", sa.String(120), nullable=False, server_default=""),
        sa.Column("time_label", sa.String(40), nullable=False, server_default="9:00 AM"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'taken', 'skipped')",
            name="ck_care_medicines_status",
        ),
    )
    op.create_index("ix_care_medicines_patient", "care_medicines", ["patient_profile_id"])

    op.create_table(
        "care_appointments",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "patient_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("patient_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("doctor_name", sa.String(120), nullable=False),
        sa.Column("hospital", sa.String(160), nullable=False, server_default="Clinic"),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "reminder_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "reminder_lead",
            sa.String(40),
            nullable=False,
            server_default="1 hour before",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_care_appointments_patient_date",
        "care_appointments",
        ["patient_profile_id", "scheduled_at"],
    )

    op.create_table(
        "care_tasks",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "patient_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("patient_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("category", sa.String(30), nullable=False, server_default="water"),
        sa.Column("target", sa.String(120), nullable=False, server_default=""),
        sa.Column(
            "completed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_care_tasks_patient", "care_tasks", ["patient_profile_id"])

    op.create_table(
        "care_emergency_contacts",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "patient_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("patient_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("relation", sa.String(60), nullable=False, server_default="Family"),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_care_emergency_contacts_patient",
        "care_emergency_contacts",
        ["patient_profile_id"],
    )

    op.create_table(
        "care_safety_settings",
        sa.Column(
            "patient_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("patient_profiles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "location_consent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "safe_radius_meters",
            sa.Float(),
            nullable=False,
            server_default=sa.text("500"),
        ),
        sa.Column(
            "safe_zone_label",
            sa.String(120),
            nullable=False,
            server_default="Home safe area",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "care_history_entries",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "patient_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("patient_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entry_type", sa.String(20), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("badge", sa.String(32), nullable=False, server_default="Logged"),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "entry_type IN ('medicine', 'task', 'appointment', 'sos')",
            name="ck_care_history_type",
        ),
    )
    op.create_index(
        "ix_care_history_patient_time",
        "care_history_entries",
        ["patient_profile_id", "recorded_at"],
    )


def downgrade():
    op.drop_index("ix_care_history_patient_time", table_name="care_history_entries")
    op.drop_table("care_history_entries")
    op.drop_table("care_safety_settings")
    op.drop_index(
        "ix_care_emergency_contacts_patient",
        table_name="care_emergency_contacts",
    )
    op.drop_table("care_emergency_contacts")
    op.drop_index("ix_care_tasks_patient", table_name="care_tasks")
    op.drop_table("care_tasks")
    op.drop_index(
        "ix_care_appointments_patient_date",
        table_name="care_appointments",
    )
    op.drop_table("care_appointments")
    op.drop_index("ix_care_medicines_patient", table_name="care_medicines")
    op.drop_table("care_medicines")
