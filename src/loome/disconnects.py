"""Inline disconnect connectors (Molex, Deutsch DT, AMP MQS, …).

Kept in a separate module so it can import from both ``model`` (wire types)
and ``ports`` (Port subclasses) without creating a circular import.
"""

from __future__ import annotations

import copy
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NoReturn

from ._internal.endpoints import endpoint_description
from ._internal.names import default_signal_name
from .model import Pin, ShieldGroup, SpliceNode, Terminal, WireSegment, _validate_identity
from .ports import HSDB, RS232, CanBus, Port

if TYPE_CHECKING:
    from .harness import Harness

# ── disconnect pins ────────────────────────────────────────────────────────


@dataclass
class DisconnectPin:
    """One pin slot on a `Disconnect`. Carries one or more WireSegments.

    For point-to-point disconnects (Pin↔Pin, Port↔Port) the pin covers exactly
    one segment. For a CAN-bus disconnect the pin (H or L) covers every
    device's H/L stub on that bus — the disconnect crimp ties them together.
    """

    number: int | str
    signal_name: str = ""
    _attr_name: str = field(default="", repr=False)
    _disconnect: "Disconnect | None" = field(default=None, repr=False)
    _segments: list[WireSegment] = field(default_factory=list, repr=False)
    _can_pair: tuple[int, int] | None = field(default=None, repr=False)
    _can_bus: object | None = field(default=None, repr=False)
    _can_rail: str = field(default="", repr=False)  # "high" or "low" when set
    _shield_group: ShieldGroup | None = field(default=None, repr=False)

    @property
    def _segment(self) -> WireSegment | None:
        """Backward-compat: first bound segment (None if no segments yet)."""
        return self._segments[0] if self._segments else None

    def between(self, a: object, b: object, *, conductor_id: str | None = None) -> DisconnectPin:
        """Bind the segment with endpoints {a, b} to this pin.

        Set ``conductor_id`` to select one of several parallel conductors.
        Resolution is deferred — the segment lookup happens when the harness
        first iterates segments — so callers may declare the disconnect before
        the wires it sits on. Returns ``self`` for fluency.
        """
        _validate_identity(conductor_id, "conductor_id")
        if self._disconnect is None:
            _bind_disconnect_pin(self, a, b, conductor_id)
            return self
        self._disconnect._pending.append((self, a, b, conductor_id))
        return self


# ── disconnect ─────────────────────────────────────────────────────────────


class Disconnect:
    """A standalone, inline connector pair (Molex, Deutsch DT, AMP MQS, ...).

    ``max_pins`` caps the number of occupied slots, including shield drains.
    Pins are physical-layout metadata bolted onto already-declared wires. The
    `between(a, b)` API accepts either a single Pin pair (one disconnect pin)
    or a Port pair of the same type (one disconnect pin per inner segment).

    Two construction styles, parallel to ``Connector``:

      Imperative::

          wing_root = Disconnect("DC1", label="L wing root", part_number="DT06-12S")

      Declarative::

          class DT12(Disconnect):
              power = DisconnectPin(1, "Power")
              gnd   = DisconnectPin(2, "Ground")

          wing_root = DT12("DC1")
    """

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for attr_name, val in vars(cls).items():
            if isinstance(val, DisconnectPin) and not val._attr_name:
                val._attr_name = attr_name
                if not val.signal_name:
                    val.signal_name = default_signal_name(attr_name)

    def __init__(self, id: str, label: str = "", part_number: str = "", *, max_pins: int | None = None) -> None:
        if max_pins is not None and (type(max_pins) is not int or max_pins < 1):
            raise ValueError("max_pins must be a positive integer")
        self.max_pins = max_pins
        self.id = id
        self.label = label
        self.part_number = part_number
        self._pins: dict[int | str, DisconnectPin] = {}
        self._pending: list[tuple[DisconnectPin, object, object, str | None]] = []
        self._pending_can: deque[tuple[DisconnectPin, DisconnectPin, CanBus, CanBus]] = deque()
        self._port_drains: list[tuple[DisconnectPin, list[DisconnectPin]]] = []
        self._optional_grounds: set[int] = set()
        for cls in reversed(type(self).__mro__):
            if not (isinstance(cls, type) and issubclass(cls, Disconnect)):
                continue
            for attr_name, val in vars(cls).items():
                if isinstance(val, DisconnectPin):
                    pin = copy.copy(val)
                    pin._segments = []
                    pin._disconnect = self
                    setattr(self, attr_name, pin)
                    self._pins[pin.number] = pin
        self._check_capacity(len(self._pins))

    def resolve(self, harness: Harness | None = None, *, _active_ids: set[int] | None = None) -> None:
        """Resolve any pending ``between()`` bindings against now-existing wires.

        Idempotent. Called automatically by ``Harness.segments()`` and
        ``layout()`` so user code can declare disconnects before or after the
        wires they sit on. The harness is required for CAN-bus disconnects so
        ``CanBusLine`` adjacency can be checked.
        """
        if harness is not None and _active_ids is None:
            _active_ids = {id(seg) for seg in harness._effective_segments()}
        planned: dict[int, tuple[DisconnectPin, WireSegment]] = {}
        by_segment: dict[int, DisconnectPin] = {}
        unused_grounds: list[DisconnectPin] = []
        for pin, a, b, conductor_id in self._pending:
            seg = _find_segment_between(a, b, conductor_id, _active_ids)
            if seg is None and id(pin) in self._optional_grounds:
                unused_grounds.append(pin)
                continue
            if seg is None:
                _raise_missing_segment(pin, a, b, conductor_id)
            previous = planned.get(id(pin))
            if previous is not None and previous[1] is not seg:
                raise ValueError(
                    f"Disconnect pin {_describe_disconnect_pin(pin)} is already bound to a different segment"
                )
            _validate_binding(pin, seg, by_segment.get(id(seg)))
            planned[id(pin)] = (pin, seg)
            by_segment[id(seg)] = pin
        drains = _plan_shield_drains(self, [seg for _, seg in planned.values()], _active_ids)

        existing_shields = {id(pin._shield_group) for pin in self._pins.values() if pin._shield_group is not None}
        can_drains = {
            id(port_a._high.shield_group)
            for _, _, port_a, _ in self._pending_can
            if harness is not None and port_a._high.shield_group is not None
        }
        self._check_capacity(len(self._pins) - len(unused_grounds) + len(drains) + len(can_drains - existing_shields))

        if self._pending_can and harness is not None:
            while self._pending_can:
                h_pin, l_pin, port_a, port_b = self._pending_can[0]
                _resolve_can_disconnect(harness, h_pin, l_pin, port_a, port_b)
                self._pending_can.popleft()

        for pin, seg in planned.values():
            _attach_disconnect_pin_to_segment(pin, seg)
        if unused_grounds:
            unused_ids = {id(pin) for pin in unused_grounds}
            self._pending = [binding for binding in self._pending if id(binding[0]) not in unused_ids]
        for pin in unused_grounds:
            del self._pins[pin.number]
        self._optional_grounds.clear()

        for sg, attach_pins in drains:
            self._allocate_shield_drain_pin(sg, attach_pins)
        for drain, signal_pins in self._port_drains:
            seg = signal_pins[0]._segment
            if seg is not None:
                for end in (seg.end_a, seg.end_b):
                    if isinstance(end, Pin) and all(existing is not drain for existing in end.disconnect_pins):
                        end.disconnect_pins.append(drain)

    def __getitem__(self, number: int | str) -> DisconnectPin:
        return self._pins[number]

    def display_name(self) -> str:
        return self.label or self.id

    def _check_capacity(self, count: int) -> None:
        if self.max_pins is not None and count > self.max_pins:
            raise ValueError(f"Disconnect {self.id!r} needs {count} pins but max_pins is {self.max_pins}")

    def _allocate_pins(
        self, requests: list[tuple[int | str | None, str, bool]], *, reuse: bool = False
    ) -> list[DisconnectPin]:
        """Stage a group of requested slots before changing the disconnect."""
        pins = self._pins.copy()
        optional = self._optional_grounds.copy()
        allocated = []
        for requested_number, signal_name, is_optional in requests:
            number = requested_number
            if number is None:
                number = max((n for n in pins if isinstance(n, int)), default=0) + 1
            pin = pins.get(number)
            if pin is None:
                pin = DisconnectPin(number, signal_name)
                pin._disconnect = self
                pins[number] = pin
                if is_optional:
                    optional.add(id(pin))
            elif not reuse:
                raise ValueError(f"Disconnect {self.id!r} already has a pin numbered {number!r}")
            allocated.append(pin)
        self._check_capacity(len(pins) - len(optional))
        self._pins = pins
        self._optional_grounds = optional
        return allocated

    def _allocate_pin(self, number: int | str | None = None, signal_name: str = "") -> DisconnectPin:
        return self._allocate_pins([(number, signal_name, False)])[0]

    def between(
        self,
        a,
        b,
        *,
        pins: list[int | str] | None = None,
        conductor_id: str | None = None,
    ) -> list[DisconnectPin]:
        """Bind one or more pre-declared segments to disconnect pins.

        - Wire endpoints: find a segment with endpoints {a, b}, optionally selected by ``conductor_id``.
        - ``Port, Port`` (same subclass): enumerates per-rail segments and binds
          each to its own auto- or explicitly-numbered disconnect pin.
        """
        _validate_identity(conductor_id, "conductor_id")
        if conductor_id is not None and (isinstance(a, Port) or isinstance(b, Port)):
            raise ValueError("conductor_id requires two wire endpoints")
        if isinstance(a, CanBus) and isinstance(b, CanBus):
            slots = list(pins) if pins is not None else [None, None]
            if len(slots) != 2:
                raise ValueError(f"CAN-bus Disconnect.between needs 2 pins (H, L); got {len(slots)}")
            h_slot, l_slot = slots
            h_pin, l_pin = self._allocate_pins([(h_slot, "CAN H", False), (l_slot, "CAN L", False)], reuse=True)
            self._pending_can.append((h_pin, l_pin, a, b))
            return [h_pin, l_pin]

        if isinstance(a, Port) and isinstance(b, Port):
            if type(a) is not type(b):
                raise TypeError(
                    f"Disconnect.between requires both ports to be the same type; "
                    f"got {type(a).__name__} and {type(b).__name__}"
                )
            pairs = _port_pin_pairs(a, b, pins=pins)
        elif isinstance(a, Port) or isinstance(b, Port):
            raise TypeError(
                "Disconnect.between requires both arguments to be of the same kind (both Port, or both wire endpoints)"
            )
        elif isinstance(a, (Pin, SpliceNode, Terminal)) and isinstance(b, (Pin, SpliceNode, Terminal)):
            pairs: list[tuple[object, object, str]] = [(a, b, "")]
        else:
            raise TypeError(
                f"Disconnect.between expects wire-endpoint or Port arguments; "
                f"got {type(a).__name__} and {type(b).__name__}"
            )

        if pins is not None and len(pins) != len(pairs):
            raise ValueError(
                f"`pins=` length {len(pins)} does not match the {len(pairs)} segment(s) "
                f"discovered between {a!r} and {b!r}"
            )

        requests = [
            (
                pins[i] if pins is not None else None,
                name_hint,
                isinstance(a, RS232) and pa is a._gnd and pins is None,
            )
            for i, (pa, _, name_hint) in enumerate(pairs)
        ]
        # The two port shield groups represent one foil. Allocate its drain
        # alongside the signal pins so a capacity error leaves all slots free.
        shield = next(
            (sg for port in (a, b) if (sg := _port_shield_group(port)) is not None and not sg.cable_only),
            None,
        )
        if shield is not None and pairs:
            requests.append((None, shield.label or "Shield", False))
        result = self._allocate_pins(requests, reuse=True)
        if shield is not None and pairs:
            drain = result.pop()
            drain._shield_group = shield
            self._port_drains.append((drain, result))

        for pin, (pa, pb, name_hint) in zip(result, pairs, strict=True):
            if not pin.signal_name and name_hint:
                pin.signal_name = name_hint
            pin.between(pa, pb, conductor_id=conductor_id)

        return result

    def between_shield(self, shield_group: ShieldGroup, *, number: int | str | None = None) -> DisconnectPin:
        """Explicitly allocate a shield-drain pin for ``shield_group``.

        Use this when auto-detection won't fire — e.g. a shield foil that only
        partially passes through this disconnect (a pigtail break-out), or to
        choose a specific pin number. Idempotent: returns the existing pin if
        one is already allocated for this shield group.
        """
        for p in self._pins.values():
            if p._shield_group is shield_group:
                return p
        attach_pin = _first_shielded_attach_pin_from_group(shield_group)
        return self._allocate_shield_drain_pin(shield_group, attach_pin, number=number)

    def _allocate_shield_drain_pin(
        self,
        sg: ShieldGroup,
        attach_pins: Pin | list[Pin] | None,
        *,
        number: int | str | None = None,
    ) -> DisconnectPin:
        signal_name = sg.label or "Shield"
        pin = self._allocate_pin(number=number, signal_name=signal_name)
        pin._shield_group = sg
        if attach_pins is None:
            return pin
        if isinstance(attach_pins, Pin):
            attach_pins = [attach_pins]
        for ap in attach_pins:
            if pin not in ap.disconnect_pins:
                ap.disconnect_pins.append(pin)
        return pin


# ── private helpers ────────────────────────────────────────────────────────


def _segments_between(a: object, b: object) -> Iterator[WireSegment]:
    candidates = getattr(a, "_connections", None) or getattr(b, "_connections", None) or []
    for seg in candidates:
        if (seg.end_a is a and seg.end_b is b) or (seg.end_a is b and seg.end_b is a):
            yield seg


def _find_segment_between(
    a: object, b: object, conductor_id: str | None = None, active_ids: set[int] | None = None
) -> WireSegment | None:
    matches = [
        seg
        for seg in _segments_between(a, b)
        if (active_ids is None or id(seg) in active_ids) and (conductor_id is None or seg.conductor_id == conductor_id)
    ]
    if len(matches) > 1:
        detail = "specify conductor_id" if conductor_id is None else f"conductor_id {conductor_id!r} is not unique"
        raise ValueError(f"Multiple wire segments between {_endpoint_repr(a)} and {_endpoint_repr(b)}; {detail}")
    return matches[0] if matches else None


def _bind_disconnect_pin(pin: DisconnectPin, a: object, b: object, conductor_id: str | None = None) -> WireSegment:
    """Find the segment with endpoints {a, b} and bind it to ``pin``."""
    seg = _find_segment_between(a, b, conductor_id)
    if seg is None:
        _raise_missing_segment(pin, a, b, conductor_id)
    _validate_binding(pin, seg)
    _attach_disconnect_pin_to_segment(pin, seg)
    return seg


def _raise_missing_segment(pin: DisconnectPin, a: object, b: object, conductor_id: str | None = None) -> NoReturn:
    detail = f" with conductor_id {conductor_id!r}" if conductor_id is not None else ""
    raise ValueError(
        f"Disconnect pin {_describe_disconnect_pin(pin)}: no wire segment found between "
        f"{_endpoint_repr(a)} and {_endpoint_repr(b)}{detail} in the effective harness wiring"
    )


def _validate_binding(pin: DisconnectPin, seg: WireSegment, planned_pin: DisconnectPin | None = None) -> None:
    existing_pin = planned_pin if planned_pin is not None else seg.disconnect_pin
    if existing_pin is not None and existing_pin is not pin:
        raise ValueError(
            f"Segment {_endpoint_repr(seg.end_a)} ↔ {_endpoint_repr(seg.end_b)} already passes through "
            f"disconnect pin {_describe_disconnect_pin(existing_pin)}"
        )
    if pin._segments and not any(s is seg for s in pin._segments):
        raise ValueError(f"Disconnect pin {_describe_disconnect_pin(pin)} is already bound to a different segment")


def _attach_disconnect_pin_to_segment(pin: DisconnectPin, seg: WireSegment) -> None:
    """Mark a segment as passing through its validated disconnect pin."""
    if not any(s is seg for s in pin._segments):
        pin._segments.append(seg)
    seg.disconnect_pin = pin


def _port_pin_pairs(a, b, *, pins: list[int | str] | None) -> list[tuple[Pin, Pin, str]]:
    """Discover the (pin_a, pin_b, signal_hint) tuples for a Port↔Port disconnect.

    Handles per-port crossover semantics: RS232 and HSDB pair TX↔RX.
    ``CanBus`` is handled separately by the caller because its segments are
    not direct.
    """
    if isinstance(a, RS232):
        ordered: list[tuple[Pin, Pin, str]] = []
        if a._tx is not None and b._rx is not None:
            ordered.append((a._tx, b._rx, f"{a._name} TX↔RX"))
        if a._rx is not None and b._tx is not None:
            ordered.append((a._rx, b._tx, f"{a._name} RX↔TX"))
        if a._gnd is not None and b._gnd is not None:
            has_ground = next(_segments_between(a._gnd, b._gnd), None) is not None
            already_wired = any(next(_segments_between(pa, pb), None) is not None for pa, pb, _ in ordered)
            if has_ground or (not already_wired and (pins is None or len(pins) != len(ordered))):
                ordered.append((a._gnd, b._gnd, f"{a._name} GND"))
        return ordered

    if isinstance(a, HSDB):
        return [
            (a._tx_a, b._rx_a, f"{a._name} TX A↔RX A"),
            (a._tx_b, b._rx_b, f"{a._name} TX B↔RX B"),
            (a._rx_a, b._tx_a, f"{a._name} RX A↔TX A"),
            (a._rx_b, b._tx_b, f"{a._name} RX B↔TX B"),
        ]

    pairs: list[tuple[Pin, Pin, str]] = []
    for attr in a._pin_attrs:
        pa = getattr(a, f"_{attr}", None)
        pb = getattr(b, f"_{attr}", None)
        if isinstance(pa, Pin) and isinstance(pb, Pin):
            hint = f"{getattr(a, '_name', type(a).__name__)} {attr}"
            pairs.append((pa, pb, hint))
    return pairs


def _resolve_can_disconnect(harness, h_pin: DisconnectPin, l_pin: DisconnectPin, port_a, port_b) -> None:
    """Bind every CAN H/L stub on a bus to the disconnect's H/L pins.

    Validates that the two CAN ports belong to the same ``CanBusLine`` and are
    adjacent (so the disconnect splits the bus into two halves). Each device on
    the bus has H and L stub segments to a shared OffPageReference; we mark
    every such segment with the corresponding disconnect pin so the renderer
    annotates the row and BoM lists the rail under the disconnect.
    """
    bus = _find_can_bus_for_ports(harness, port_a, port_b)
    if bus is None:
        bus_count = len(getattr(harness, "can_buses", []) or [])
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
    low_seg = _stub_segment_for(low_side._low)
    high_seg = _stub_segment_for(high_side._high)

    h_pin._can_pair = l_pin._can_pair = (id(devices[min(idx_a, idx_b)]), id(devices[max(idx_a, idx_b)]))
    h_pin._can_bus = bus
    h_pin._can_rail = "high"
    if not h_pin.signal_name:
        h_pin.signal_name = f"{bus.name} CAN H"
    l_pin._can_bus = bus
    l_pin._can_rail = "low"
    if not l_pin.signal_name:
        l_pin.signal_name = f"{bus.name} CAN L"
    low_side._low.disconnect_pins.extend([h_pin, l_pin])
    high_side._high.disconnect_pins.extend([h_pin, l_pin])
    l_pin._segments.append(low_seg)
    h_pin._segments.append(high_seg)

    # CAN bus shields are single_oval and shared across the whole bus, so
    # coverage detection doesn't apply. Always allocate a shield drain pin
    # when the disconnect splits the bus.
    sg = port_a._high.shield_group
    disc = h_pin._disconnect
    if sg is not None and disc is not None and not any(p._shield_group is sg for p in disc._pins.values()):
        s_pin = disc._allocate_shield_drain_pin(sg, None)
        # CAN annotates both sides of the split (low_side._low and high_side._high)
        # with H+L pins; the shield drain rides along on the same rows.
        low_side._low.disconnect_pins.append(s_pin)
        high_side._high.disconnect_pins.append(s_pin)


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


def _find_can_bus_for_ports(harness, port_a, port_b):
    """Return the CanBusLine in ``harness`` covering both CAN ports' H pins, or None."""
    for bus in getattr(harness, "can_buses", []) or []:
        if bus.covers_pin(port_a._high) and bus.covers_pin(port_b._high):
            return bus
    return None


def _port_shield_group(port: object) -> ShieldGroup | None:
    """Return the ShieldGroup carried by a port, or None.

    Different port classes store the group differently: most use ``self._sg``,
    but ``CanBus`` doesn't — its inner pins each carry ``shield_group``. Use
    the inner pins as the universal fallback.
    """
    sg = getattr(port, "_sg", None)
    if isinstance(sg, ShieldGroup):
        return sg
    pins_fn = getattr(port, "_inner_pins", None)
    if callable(pins_fn):
        for p in pins_fn():
            if p.shield_group is not None:
                return p.shield_group
    return None


def _first_shielded_attach_pin_from_group(sg: ShieldGroup) -> list[Pin]:
    for seg in sg.segments:
        ends = [ep for ep in (seg.end_a, seg.end_b) if isinstance(ep, Pin)]
        if ends:
            return ends
    return [sg.pins[0]] if sg.pins else []


def _plan_shield_drains(
    disc: Disconnect, pending: list[WireSegment], active_ids: set[int] | None
) -> list[tuple[ShieldGroup, list[Pin]]]:
    """Detect standalone Shield(...) groups that pass through the disconnect.

    Walks the segments bound to each signal pin, groups by shield_group, and
    allocates a single shield-drain ``DisconnectPin`` per fully-covered group.
    Partial coverage raises — physically impossible for a single foil to skip
    the connector for some wires but not others. Use ``between_shield()`` to
    override.
    """
    bound_by_sg: dict[int, tuple[ShieldGroup, set[int]]] = {}
    for seg in (*pending, *(seg for pin in disc._pins.values() for seg in pin._segments)):
        sg = seg.shield_group
        if sg is None or sg.cable_only or sg.single_oval:
            continue
        if active_ids is not None and id(seg) not in active_ids:
            continue
        entry = bound_by_sg.setdefault(id(sg), (sg, set()))
        entry[1].add(id(seg))

    drains = []
    for sg, bound_ids in bound_by_sg.values():
        if any(p._shield_group is sg for p in disc._pins.values()):
            continue
        total = len({id(s) for s in sg.segments if active_ids is None or id(s) in active_ids})
        bound = len(bound_ids)
        if bound == 0 or total == 0:
            continue
        if bound < total:
            raise ValueError(
                f"Disconnect {disc.id!r}: shield group {sg.label or '<unnamed>'!r} has "
                f"{bound}/{total} segment(s) passing through this disconnect — partial "
                f"coverage is physically impossible for a continuous foil. Either route "
                f"the remaining segments through the disconnect, or call "
                f"between_shield() to allocate a drain pin explicitly."
            )
        attach_pins: list[Pin] = []
        for seg in sg.segments:
            if id(seg) in bound_ids:
                ends = [ep for ep in (seg.end_a, seg.end_b) if isinstance(ep, Pin)]
                if ends:
                    attach_pins = ends
                    break
        drains.append((sg, attach_pins))
    return drains


def _describe_disconnect_pin(pin: DisconnectPin) -> str:
    disc = pin._disconnect
    if disc is None:
        return f"pin {pin.number}"
    return f"{disc.id}:{pin.number}"


def _endpoint_repr(ep) -> str:
    return endpoint_description(ep)
