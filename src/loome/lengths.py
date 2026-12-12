"""Convert routed distances into cut lengths at the physical run boundary."""

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from math import isfinite

_MM = {"mm": Decimal("1"), "cm": Decimal("10"), "m": Decimal("1000"), "in": Decimal("25.4"), "ft": Decimal("304.8")}


@dataclass(frozen=True, kw_only=True)
class LengthPolicy:
    """Allowances and rounding are expressed in the output unit, per physical cut."""

    unit: str | None = None
    slack_percent: float = 0
    extra_per_end: float = 0
    minimum: float = 0
    round_up: float = 0

    def __post_init__(self):
        if self.unit is not None and self.unit not in _MM:
            raise ValueError(f"Unsupported cut length unit {self.unit!r}")
        for name in ("slack_percent", "extra_per_end", "minimum", "round_up"):
            value = getattr(self, name)
            if not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")

    def cut_length(self, route: float | None, source_unit: str) -> float | None:
        if self.unit and source_unit not in _MM:
            raise ValueError(f"Cannot convert from length unit {source_unit!r}")
        if route is None:
            return None
        if not isfinite(route) or route < 0:
            raise ValueError("Routed length must be finite and nonnegative")
        if not any((self.unit, self.slack_percent, self.extra_per_end, self.minimum, self.round_up)):
            return route
        # Bundle arithmetic uses floats. Remove addition noise before rounding up.
        length = Decimal(format(route, ".15g"))
        if self.unit and self.unit != source_unit:
            length = length * _MM[source_unit] / _MM[self.unit]
        length *= 1 + Decimal(str(self.slack_percent)) / 100
        length += 2 * Decimal(str(self.extra_per_end))
        length = max(length, Decimal(str(self.minimum)))
        if self.round_up:
            step = Decimal(str(self.round_up))
            length = (length / step).to_integral_value(rounding=ROUND_CEILING) * step
        return float(length)
