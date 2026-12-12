"""First-class bus entities (CAN, future: 1-Wire, I2C, etc.).

A `CanBusLine` models the physical ordering of CAN devices along a daisy-chain
and lets the bundle renderer draw one continuous bus track with stubs at each
device. Bus length is derived from bundle trunk distances between adjacent
devices. Per-pin "wire" length (for BoM / schematic annotations) is just the
stub from the connector to the tap point at its breakout.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .model import Component, Connector, Pin, WireSegment
from .ports import CanBus

if TYPE_CHECKING:
    from .bundles import Attachment
    from .harness import Harness


@dataclass
class CanBusLine:
    name: str
    devices: list[Connector]
    terminations: tuple[Connector, ...] = field(init=False)
    _pin_ids: set[int] = field(default_factory=set, init=False, repr=False)
    _connector_of_pin: dict[int, Connector] = field(default_factory=dict, init=False, repr=False)

    _termination_straps: dict[int, tuple[WireSegment, ...]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        for dev in self.devices:
            # Register instance pins
            for pv in vars(dev).values():
                if isinstance(pv, Pin) and pv.shield_group is not None and pv.shield_group.single_oval:
                    self._pin_ids.add(id(pv))
                    self._connector_of_pin[id(pv)] = dev
            # Register class-level pins too — Port auto-connections live on the
            # class, so segments emitted from class pins need to map back here.
            # Walk the MRO so subclassed connectors (e.g. GSA28RollServo.J281
            # inheriting from GSA28.J281) pick up pins defined on the parent.
            seen: set[str] = set()
            for c in type(dev).__mro__:
                if not (isinstance(c, type) and issubclass(c, Connector)):
                    continue
                for name, pv in vars(c).items():
                    if name in seen:
                        continue
                    if isinstance(pv, Pin) and pv.shield_group is not None and pv.shield_group.single_oval:
                        seen.add(name)
                        self._pin_ids.add(id(pv))
                        self._connector_of_pin.setdefault(id(pv), dev)

        ends = self.devices[:1] + self.devices[-1:]
        self.terminations = tuple({id(connector): connector for connector in ends}.values())
        for conn in self.terminations:
            comp = getattr(conn, "_component", None)
            terminate = getattr(comp, "can_terminate", None)
            if callable(terminate):
                before = _component_connections(comp)
                terminate()
                self._termination_straps[id(conn)] = tuple(
                    segment
                    for key, segment in _component_connections(comp).items()
                    if key not in before
                    and all(isinstance(pin, Pin) and pin._component is comp for pin in (segment.end_a, segment.end_b))
                )

    def termination_count(self, connector: Connector, active_segments: set[int]) -> int:
        """Count active termination straps and external adapters for a device."""
        adapters = sum(high._can_terminated and low._can_terminated for high, low in _can_pin_pairs(connector))
        straps = self._termination_straps.get(id(connector), ())
        return adapters + int(any(id(segment) in active_segments for segment in straps))

    def covers_pin(self, pin: Pin) -> bool:
        return id(pin) in self._pin_ids

    def connector_for_pin(self, pin: Pin) -> Connector | None:
        return self._connector_of_pin.get(id(pin))

    def segments(self, harness: "Harness") -> list[tuple[Connector, Connector, float]]:
        """Return (device_a, device_b, trunk_distance) for each adjacent pair."""
        result: list[tuple[Connector, Connector, float]] = []
        for a, b in zip(self.devices, self.devices[1:]):
            att_a = _attachment_for(harness, a)
            att_b = _attachment_for(harness, b)
            if att_a is None or att_b is None:
                continue
            if att_a.breakout.bundle is not att_b.breakout.bundle:
                continue
            d = att_a.breakout.bundle.distance(att_a.breakout, att_b.breakout)
            result.append((a, b, d))
        return result

    def resolved_length(self, harness: "Harness") -> float | None:
        segs = self.segments(harness)
        if not segs or len(segs) != len(self.devices) - 1:
            return None
        return sum(d for _, _, d in segs)

    def segment_length_for(self, pin: Pin, harness: "Harness") -> float | None:
        """Length of the stub from a CAN pin's connector out to the bus tap."""
        dev = self.connector_for_pin(pin)
        if dev is None:
            return None
        att = _attachment_for(harness, dev)
        return att.leg_length if att is not None else None

    def stub_lengths_for(self, pin: Pin, harness: "Harness") -> list[tuple[float, Connector]]:
        """Physical wire lengths out of this pin to each adjacent bus device.

        Returns ``(length, neighbor)`` pairs: an intermediate device yields two
        (prev and next); an end device yields one. Each length is
        ``leg_self + trunk_distance(self, neighbor) + leg_neighbor``.
        """
        dev = self.connector_for_pin(pin)
        if dev is None:
            return []
        try:
            dev_idx = self.devices.index(dev)
        except ValueError:
            return []
        att = _attachment_for(harness, dev)
        if att is None:
            return []
        results: list[tuple[float, Connector]] = []
        for neighbor_idx in (dev_idx - 1, dev_idx + 1):
            if not (0 <= neighbor_idx < len(self.devices)):
                continue
            neighbor = self.devices[neighbor_idx]
            distance = routed_length(harness, dev, neighbor)
            if distance is not None:
                results.append((distance, neighbor))
        return results


def _can_pin_pairs(connector: Connector) -> tuple[tuple[Pin, Pin], ...]:
    """Find instance pins without rebinding CAN descriptors."""
    names = dict.fromkeys(name for cls in type(connector).__mro__ for name in vars(cls))
    return tuple(
        (getattr(connector, f"{name}_high"), getattr(connector, f"{name}_low"))
        for name in names
        if isinstance(getattr(type(connector), name), CanBus)
    )


def _component_connections(component: Component) -> dict[int, WireSegment]:
    return {
        id(segment): segment
        for owner in (component, *component._connectors.values())
        for pin in vars(owner).values()
        if isinstance(pin, Pin)
        for segment in pin._connections
    }


def routed_length(harness: "Harness", start: object, end: object) -> float | None:
    """Measure both endpoint legs and the trunk within the start bundle."""
    source = _attachment_for(harness, start)
    if source is None:
        return None
    bundle = source.breakout.bundle
    target = bundle.attachment_for(end)
    if target is None:
        return None
    return source.leg_length + bundle.distance(source.breakout, target.breakout) + target.leg_length


def _attachment_for(harness: "Harness", target: object) -> "Attachment | None":
    for bundle in harness.bundles:
        att = bundle.attachment_for(target)
        if att is not None:
            return att
    return None
