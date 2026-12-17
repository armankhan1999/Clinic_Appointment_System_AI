"""Tables of the compliance context (data LLD 3.15). `tenant_identifier_patterns` is of revision 0011."""

from datetime import datetime

from sqlalchemy import CheckConstraint, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import MutableRow, mutable_keys


class TenantIdentifierPattern(MutableRow, Base):
    """A tenant's own identifier, such as its UHID format, that the redactor removes from text."""

    __tablename__ = "tenant_identifier_patterns"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "entity_label"),
        CheckConstraint("status IN ('draft', 'tested', 'active', 'disabled')", name="status"),
        CheckConstraint("char_length(regex) BETWEEN 1 AND 200", name="regex"),
        CheckConstraint("status <> 'active' OR tested_at IS NOT NULL", name="active"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 80 AND char_length(entity_label) BETWEEN 1 AND 60 "
            "AND cardinality(context_words) <= 50",
            name="lengths",
        ),
    )

    name: Mapped[str]
    entity_label: Mapped[str]
    regex: Mapped[str]
    context_words: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    tested_at: Mapped[datetime | None]
