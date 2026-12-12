"""Resolve a CAN diagram row from its bound port and physical bus order."""

from __future__ import annotations

from dataclasses import dataclass

from ..buses import _can_pin_pairs, routed_length
from ..harness import Harness
from ..model import Connector, Pin


@dataclass(frozen=True)
class CanRow:
    neighbor: Connector | None
    target: Pin | None = None
    cable_id: str | None = None
    side: str = ""
    length: float | None = None


def can_row(pin: Pin | None, harness: Harness) -> CanRow | None:
    """High rows point to the previous tap and low rows to the next."""
    if pin is None or pin._connector is None or not (pin.shield_group and pin.shield_group.single_oval):
        return None
    local = pin._connector
    pairs = _can_pin_pairs(local)
    buses = [bus for bus in harness.can_buses if bus.covers_pin(pin)]
    if len(pairs) != 1 or len(buses) != 1:
        return None
    high, low = pairs[0]
    if pin is not high and pin is not low:
        return None
    bus = buses[0]
    position = bus.devices.index(local)
    adjacent = position - 1 if pin is high else position + 1
    if not 0 <= adjacent < len(bus.devices):
        return CanRow(None)
    neighbor = bus.devices[adjacent]
    remote_pairs = _can_pin_pairs(neighbor)
    target = remote_pairs[0][1 if pin is high else 0] if len(remote_pairs) == 1 else None
    pair = (id(neighbor), id(local)) if pin is high else (id(local), id(neighbor))
    cable = harness._can_pair_ids.get((id(bus), *pair))
    disconnect = next((p._disconnect for p in pin.disconnect_pins if p._can_bus is bus and p._can_pair == pair), None)
    side = ("B" if pin is high else "A") if disconnect is not None else ""
    return CanRow(neighbor, target, cable, side, routed_length(harness, local, disconnect or neighbor))
