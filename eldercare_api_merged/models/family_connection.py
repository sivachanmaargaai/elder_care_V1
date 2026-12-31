from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class FamilyConnection(Base):
    __tablename__ = "family_connections"
    __table_args__ = (
        UniqueConstraint("caregiver_id", "recipient_hash", name="uq_family_recipient"),
        CheckConstraint("status IN ('pending','review','approved','declined','revoked')",
                        name="ck_family_connection_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    caregiver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    recipient_hash: Mapped[str] = mapped_column(String(64), index=True)
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    patient_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("patient_profiles.id", ondelete="CASCADE")
    )
    code_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    requested: Mapped[str] = mapped_column(String(120))
    granted: Mapped[str] = mapped_column(String(120), default="")
    attempts: Mapped[int] = mapped_column(default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
