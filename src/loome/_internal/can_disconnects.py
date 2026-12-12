"""Plan CAN rail and drain bindings before occupying disconnect slots."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..model import Pin, ShieldGroup, WireSegment

if TYPE_CHECKING:
    from ..buses import CanBusLine
    from ..disconnects import Disconnect, DisconnectPin
    from ..harness import Harness
    from ..ports import CanBus


@dataclass
class _CanBinding:
    bus: CanBusLine
    pair: tuple[int, int]
    high: DisconnectPin
    low: DisconnectPin
    high_side: Pin
    low_side: Pin
    high_segment: WireSegment
    low_segment: WireSegment
    shield: ShieldGroup | None
    drain: DisconnectPin | None = None

    def attach(self, disconnect: Disconnect) -> None:
        for pin, rail, segment in ((self.high, "high", self.high_segment), (self.low, "low", self.low_segment)):
            pin._can_bus = self.bus
            pin._can_pair = self.pair
            pin._can_rail = rail
            if not pin.signal_name:
                pin.signal_name = f"{self.bus.name} CAN {rail[0].upper()}"
            pin._segments.append(segment)
        for endpoint in (self.low_side, self.high_side):
            endpoint.disconnect_pins.extend((self.high, self.low))

        if self.shield is not None:
            drain = self.drain or disconnect._allocate_shield_drain_pin(self.shield, None)
            drain._can_bus = self.bus
            drain._can_pair = self.pair
            for endpoint in (self.low_side, self.high_side):
                if all(pin is not drain for pin in endpoint.disconnect_pins):
                    endpoint.disconnect_pins.append(drain)


def _plan_can_binding(
    harness: Harness, h_pin: DisconnectPin, l_pin: DisconnectPin, port_a: CanBus, port_b: CanBus
) -> _CanBinding:
    bus = _find_can_bus_for_ports(harness, port_a, port_b)
    if bus is None:
        bus_count = len(harness.can_buses)
        if bus_count == 0:
            hint = (
                " — the harness has no CanBusLine registered. If you create the bus "
                "without binding it (e.g. `CanBusLine(...)` rather than `bus = CanBusLine(...)`) "
                "autodetect can't pick it up; assign it to a variable."
            )
        else:
            bus_names = [getattr(b, "name", "?") for b in harness.can_buses]
            hint = (
                f" — checked {bus_count} bus(es) ({bus_names!r}); neither contained both "
                f"CAN ports' connectors. Verify both connectors are listed in CanBusLine.devices."
            )
        raise ValueError(
            f"Disconnect {h_pin._disconnect.id!r}: no CanBusLine in harness contains both "
            f"CAN ports passed to between(){hint}"
        )
    dev_a = bus.connector_for_pin(port_a._high)
    dev_b = bus.connector_for_pin(port_b._high)
    devices = list(bus.devices)
    try:
        idx_a = devices.index(dev_a)
        idx_b = devices.index(dev_b)
    except ValueError as exc:
        raise ValueError(
            f"Disconnect {h_pin._disconnect.id!r}: CAN port connector not found in CanBusLine {bus.name!r}"
        ) from exc
    if abs(idx_a - idx_b) != 1:
        raise ValueError(
            f"Disconnect {h_pin._disconnect.id!r}: CAN ports must be adjacent on "
            f"CanBusLine {bus.name!r} (got positions {idx_a} and {idx_b}). v1 only "
            f"supports adjacent-hop CAN disconnects."
        )

    if idx_a < idx_b:
        low_side, high_side = port_a, port_b
    else:
        low_side, high_side = port_b, port_a
    return _CanBinding(
        bus=bus,
        pair=(id(devices[min(idx_a, idx_b)]), id(devices[max(idx_a, idx_b)])),
        high=h_pin,
        low=l_pin,
        high_side=high_side._high,
        low_side=low_side._low,
        high_segment=_stub_segment_for(high_side._high),
        low_segment=_stub_segment_for(low_side._low),
        shield=port_a._high.shield_group,
    )


def _stub_segment_for(pin: Pin) -> WireSegment:
    """Return the CanBus stub segment from a port pin to the shared OPR.

    CanBus auto-connections live on the *class-level* pin (created at port
    init), so an instance pin's `_connections` may be empty even though a
    segment exists. Walk the connector class MRO to find it.
    """
    if pin._connections:
        return pin._connections[0]
    cls = pin._connector_class
    if cls is not None:
        attr = pin._attr_name
        for c in cls.__mro__:
            class_pin = vars(c).get(attr) if isinstance(c, type) else None
            if isinstance(class_pin, Pin) and class_pin._connections:
                return class_pin._connections[0]
    raise ValueError(
        f"CAN pin {pin.signal_name or pin.number!r} has no segment — has the CanBus port been initialized?"
    )


def _find_can_bus_for_ports(harness: Harness, port_a: CanBus, port_b: CanBus) -> CanBusLine | None:
    """Return the CanBusLine in ``harness`` covering both CAN ports' H pins, or None."""
    matches = [bus for bus in harness.can_buses if bus.covers_pin(port_a._high) and bus.covers_pin(port_b._high)]
    if len(matches) > 1:
        raise ValueError("CAN disconnect endpoints belong to multiple buses")
    return matches[0] if matches else None
