from datetime import date, datetime

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer,
                        String, UniqueConstraint, func, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class RangeTable(Base):
    """One version of a series' video-workstation conversion table.

    Only one table per series is active at a time.  Activating a table archives
    the previous active version; a failed swap rolls back and leaves the old
    version active.  Fits snapshot the active table they start with.
    """

    __tablename__ = "range_tables"
    __table_args__ = (
        UniqueConstraint("series_id", "version", name="one_range_table_version_per_series"),
        # At most one active table per series, even under concurrent swaps.
        Index("one_active_range_table_per_series", "series_id", unique=True,
              postgresql_where=text("active"), sqlite_where=text("active")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    label: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    switches: Mapped[list["RangeSwitch"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class RangeSwitch(Base):
    """A range switch anchored to a capture shift (day + dawn/dusk)."""

    __tablename__ = "range_switches"
    __table_args__ = (
        CheckConstraint("starts_shift IN ('dawn','dusk')", name="range_switch_shift_known"),
        UniqueConstraint("table_id", "starts_on", "starts_shift", name="one_switch_per_capture_shift"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("range_tables.id"), index=True)
    label: Mapped[str] = mapped_column(String(48))
    starts_on: Mapped[date] = mapped_column(Date)
    starts_shift: Mapped[str] = mapped_column(String(10))
    rules: Mapped[list["RangeRule"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class RangeRule(Base):
    """Factor/offset that maps a reading inside one switch back to the base unit."""

    __tablename__ = "range_rules"
    __table_args__ = (
        UniqueConstraint("switch_id", "measure_id", name="one_rule_per_switch_measure"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    switch_id: Mapped[int] = mapped_column(ForeignKey("range_switches.id"), index=True)
    measure_id: Mapped[int] = mapped_column(ForeignKey("measures.id"))
    factor: Mapped[float] = mapped_column(Float, nullable=False)
    offset: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
