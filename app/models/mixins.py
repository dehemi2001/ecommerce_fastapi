from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime
from sqlalchemy.orm import Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class SoftDeleteMixin:
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    def soft_delete(self) -> None:
        self.is_deleted = True
        self.deleted_at = utcnow()
        if hasattr(self, "is_available"):
            self.is_available = False
        if hasattr(self, "is_active"):
            self.is_active = False

    def restore(self) -> None:
        self.is_deleted = False
        self.deleted_at = None
        if hasattr(self, "is_available"):
            self.is_available = True
        if hasattr(self, "is_active"):
            self.is_active = True
