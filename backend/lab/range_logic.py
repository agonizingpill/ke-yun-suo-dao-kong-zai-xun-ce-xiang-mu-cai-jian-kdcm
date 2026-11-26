"""Pure measurement-range (量程) resolution helpers.

The video workstation can change its measuring range.  Every range switch is
anchored to a *capture* point (day + shift), never to the moment a record was
filed, so a late record still belongs to the range it was shot in.

This module deliberately has no third-party imports so the rules can be
exercised without a database or the web stack.
"""

from dataclasses import dataclass, field
from datetime import date

BASE_RANGE = "base"
BASE_RANGE_LABEL = "基准量程"


def shift_rank(shift) -> int:
    """Dawn is captured before dusk within the same service day."""
    return 0 if str(shift) == "dawn" else 1


@dataclass(frozen=True)
class RangePoint:
    """A switch point: from this capture shift on, readings use ``range_code``."""

    starts_on: date
    starts_shift: str
    range_code: str

    @property
    def order(self) -> tuple[date, int]:
        return self.starts_on, shift_rank(self.starts_shift)


@dataclass(frozen=True)
class ConversionRule:
    """Maps a raw reading inside a switched range to the measure's base unit."""

    factor: float
    offset: float = 0.0

    def apply(self, raw: float) -> float:
        return raw * self.factor + self.offset


@dataclass(frozen=True)
class Conversion:
    raw: float
    value: float
    range_code: str
    range_label: str
    unit: str | None
    converted: bool


@dataclass(frozen=True)
class RangeContext:
    """An immutable snapshot of a range table, safe to use for a whole fit."""

    points: tuple[RangePoint, ...] = ()
    rules: dict[str, dict[int, ConversionRule]] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=lambda: {BASE_RANGE: BASE_RANGE_LABEL})

    def range_at(self, day: date, shift) -> str:
        capture = (day, shift_rank(shift))
        code = BASE_RANGE
        for point in sorted(self.points, key=lambda item: item.order):
            if point.order <= capture:
                code = point.range_code
            else:
                break
        return code

    def label(self, code: str) -> str:
        return self.labels.get(code, code)

    def convert(self, measure, day: date, shift, raw: float) -> Conversion:
        code = self.range_at(day, shift)
        if code == BASE_RANGE:
            return Conversion(raw, raw, code, self.label(code), measure.unit, True)
        rule = self.rules.get(code, {}).get(measure.id)
        if rule is None:
            return Conversion(raw, raw, code, self.label(code), None, False)
        return Conversion(raw, rule.apply(raw), code, self.label(code), measure.unit, True)
