"""Composite ports — bundles of Pins plus a ``connect()`` protocol.

A Port lives on a ``Connector`` or ``Component`` class body as a descriptor:

    class MyDevice(Component):
        class J1(Connector):
            can = CanBus(1, 2)

Each Port owns a set of named inner ``Pin`` objects (e.g. ``high``/``low`` for
``CanBus``, ``tx``/``rx``/``gnd`` for ``RS232``). The :class:`Port` base class
handles the descriptor boilerplate (``__set_name__`` / ``__get__``) that
injects those pins into the owning class and binds them to the correct
instance at access time. Subclasses just declare ``_pin_attrs`` and implement
port-specific wiring logic.

Adding a new composite port means subclassing :class:`Port`, listing its
``_pin_attrs``, and implementing ``__init__`` to construct the inner pins —
the descriptor plumbing is inherited.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .model import DrainSpec, GroundSymbol, OffPageReference, Pin, ShieldGroup, WireColor, WireSegment, resolve_drain

# Sentinel meaning "caller did not supply this argument" — distinct from None
# (which means "explicitly set to floating / no drain").
_UNSET: Any = object()


@dataclass
class PortConnection:
    """Return value from port ``connect()`` methods, used by :class:`PortBuilder`."""

    primary_segment: WireSegment | None = None
    local_sg: ShieldGroup | None = None
    remote_sg: ShieldGroup | None = None
    gnd_segment: WireSegment | None = None
    segments: list[WireSegment] = field(default_factory=list)

    def all_segments(self) -> list[WireSegment]:
        result: list[WireSegment] = []
        for seg in [*self.segments, self.primary_segment, self.gnd_segment]:
            if seg is not None and not any(existing is seg for existing in result):
                result.append(seg)
        return result


class PortBuilder:
    """Fluent modifier returned by ``port >> other``.

    ``connect()`` is called immediately; modifiers mutate the already-created
    segments and shield groups rather than deferring execution.
    """

    def __init__(self, conn: PortConnection) -> None:
        self._conn = conn

    def _segments(self) -> list[WireSegment]:
        return self._conn.all_segments()

    def gauge(self, value: int | str) -> "PortBuilder":
        for seg in self._segments():
            seg.gauge = value
        return self

    def color(self, value: WireColor) -> "PortBuilder":
        for seg in self._segments():
            seg.color = value
        return self

    def system(self, value: str) -> "PortBuilder":
        for seg in self._segments():
            seg.system = value
        return self

    def ground(self, value: bool) -> "PortBuilder":
        if not value and self._conn.gnd_segment is not None:
            seg = self._conn.gnd_segment
            seg.end_a._connections.remove(seg)
            if isinstance(seg.end_b, Pin):
                seg.end_b._connections.remove(seg)
            if seg in self._conn.segments:
                self._conn.segments.remove(seg)
            self._conn.gnd_segment = None
        return self

    def drain(self, value: DrainSpec = "block") -> "PortBuilder":
        resolved = resolve_drain(value)
        if self._conn.local_sg is not None:
            self._conn.local_sg.drain = resolved
        if self._conn.remote_sg is not None:
            self._conn.remote_sg.drain_remote = resolved
        return self

    def drain_remote(self, value: DrainSpec = "block") -> "PortBuilder":
        resolved = resolve_drain(value)
        if self._conn.local_sg is not None:
            self._conn.local_sg.drain_remote = resolved
        if self._conn.remote_sg is not None:
            self._conn.remote_sg.drain = resolved
        return self

    def notes(self, value: str, *, pin: Pin | None = None) -> "PortBuilder":
        """Annotate the primary conductor or the conductor touching a specific pin at either end."""
        if pin is None:
            segment = self._conn.primary_segment
        else:
            matches = [s for s in self._segments() if pin is s.end_a or pin is s.end_b]
            if len(matches) != 1:
                raise ValueError("The selected pin must identify exactly one connected conductor")
            segment = matches[0]
        if segment is not None:
            segment.notes = value
        return self

    def notes_all(self, value: str) -> "PortBuilder":
        """Annotate all conductors still present in the connection."""
        for segment in self._segments():
            segment.notes = value
        return self


_CAN_DRAIN = GroundSymbol("_can_shield_drain_", "GND", style="open")
_RS232_BACKSHELL = GroundSymbol("_rs232_backshell_", "GND", style="open")
_ARINC_BACKSHELL = GroundSymbol("_arinc_backshell_", "GND", style="open")
_DIFFERENTIAL_PAIR_BACKSHELL = GroundSymbol("_differential_pair_backshell_", "GND", style="open")
_HSDB_BACKSHELL = GroundSymbol("_hsdb_backshell_", "GND", style="open")


class Port:
    """Descriptor base for composite-pin ports.

    Subclasses must:
      * list the pin-attribute names in ``_pin_attrs`` (tuple of strings,
        corresponding to ``self._<name>`` attributes set by ``__init__``).
      * create those inner Pin objects in ``__init__``.

    The base class handles injecting inner pins onto the owning class at
    ``__set_name__`` time (as ``<port_name>_<pin_attr>``) and returning a
    bound copy at instance access time so connections resolve to the right
    instance rather than the class-level template.
    """

    _pin_attrs: tuple[str, ...] = ()

    def __init__(self) -> None:
        self._attr_name: str = ""

    def _inner_pins(self) -> list[Pin]:
        return [p for p in (getattr(self, f"_{n}", None) for n in self._pin_attrs) if isinstance(p, Pin)]

    def __set_name__(self, owner: type, name: str) -> None:
        self._attr_name = name
        for pin_name in self._pin_attrs:
            pin = getattr(self, f"_{pin_name}", None)
            if pin is not None:
                setattr(owner, f"{name}_{pin_name}", pin)

    def __get__(self, obj: object | None, objtype: type | None = None):
        """Return a copy bound to one component/connector instance.

        Binding is intentionally stateful: each owner instance gets its own
        shield group, injected inner pins are rebound to it, and any existing
        segments touching those pins are synced to the endpoint-side shield
        fields stored on the segment.
        """
        if obj is None:
            return self
        bound = object.__new__(type(self))
        bound.__dict__.update(self.__dict__)
        bound_sg = self._bound_shield_group(obj)
        if bound_sg is not None:
            bound._sg = bound_sg
        for pin_name in self._pin_attrs:
            self._bind_instance_pin(obj, bound, pin_name, bound_sg)
        return bound

    def _bound_shield_group(self, obj: object) -> ShieldGroup | None:
        """Return or create this owner instance's copy of the template shield."""
        template_sg = getattr(self, "_sg", None)
        if not isinstance(template_sg, ShieldGroup):
            return None
        sg_attr = f"_{self._attr_name}_shield_group"
        bound_sg = getattr(obj, sg_attr, None)
        if bound_sg is None:
            bound_sg = ShieldGroup(
                label=template_sg.label,
                pins=[],
                drain=template_sg.drain,
                drain_remote=template_sg.drain_remote,
                single_oval=template_sg.single_oval,
                cable_only=template_sg.cable_only,
            )
            setattr(obj, sg_attr, bound_sg)
        return bound_sg

    def _bind_instance_pin(self, obj: object, bound: "Port", pin_name: str, bound_sg: ShieldGroup | None) -> None:
        """Attach an injected instance pin to the bound port and shield group."""
        inst_pin = getattr(obj, f"{self._attr_name}_{pin_name}", None)
        if inst_pin is None:
            return
        setattr(bound, f"_{pin_name}", inst_pin)
        if bound_sg is None:
            return
        inst_pin.shield_group = bound_sg
        if not any(p is inst_pin for p in bound_sg.pins):
            bound_sg.pins.append(inst_pin)
        self._sync_pin_segment_shields(inst_pin, bound_sg)

    @staticmethod
    def _sync_pin_segment_shields(pin: Pin, sg: ShieldGroup) -> None:
        """Keep segment endpoint shield ownership aligned after port binding."""
        for seg in pin._connections:
            if seg.end_a is pin:
                seg.end_a_shield_group = sg
            elif seg.end_b is pin:
                seg.end_b_shield_group = sg


class CanBus(Port):
    """CAN bus port: shielded HIGH/LOW pair that auto-connects to a shared off-page ref.

    All ``CanBus`` instances across a design share one ``OffPageReference``
    ("To CAN Bus"), so no explicit ``connect()`` call is needed.

    Usage::

        class MyECU(Component):
            class J1(Connector):
                can = CanBus(1, 2)          # CAN High on pin 1, CAN Low on pin 2
    """

    _pin_attrs = ("high", "low")
    _bus_ref: OffPageReference | None = None

    @classmethod
    def _ensure_ref(cls) -> OffPageReference:
        if cls._bus_ref is None:
            cls._bus_ref = OffPageReference("CAN_BUS", label="To CAN Bus")
        return cls._bus_ref

    def __init__(self, high_pin: int | str, low_pin: int | str) -> None:
        super().__init__()
        ref = CanBus._ensure_ref()
        sg = ShieldGroup(label="", pins=[], single_oval=True, drain=_CAN_DRAIN)
        self._high = Pin(high_pin, "CAN High")
        self._low = Pin(low_pin, "CAN Low")
        for p in (self._high, self._low):
            p.shield_group = sg
            sg.pins.append(p)
        # Auto-connect at class level; all instances inherit this connection.
        self._high.connect(ref)
        self._seg_low = self._low.connect(ref)

    def terminate(self) -> None:
        """Mark this CAN port as externally terminated (120Ω adapter).

        Must be called on a bound port (i.e. from a component instance method
        via ``self.J1.can.terminate()``). The renderer draws a TERM box spanning
        the H/L rows for any connector whose CAN pins are marked terminated.
        """
        self._high._can_terminated = True
        self._low._can_terminated = True

    def note(self, text: str) -> None:
        """Set a note on the CAN Low wire (bottom of the shielded pair)."""
        self._seg_low.notes = text

    @property
    def high(self) -> Pin:
        return self._high

    @property
    def low(self) -> Pin:
        return self._low


class RS232(Port):
    """RS-232 serial port: TX, RX, and optional GND, always shielded.

    ``connect()`` performs the cross-connection (TX→RX, RX→TX) automatically.

    Args:
        tx_pin: transmit pin number on this connector.
        rx_pin: receive pin number on this connector.
        gnd_pin: optional ground pin number (omit if ground is not wired).
        name: label prefix, e.g. ``"RS-232 3"``.

    Usage::

        class MyDevice(Component):
            class J1(Connector):
                rs232 = RS232(tx_pin=5, rx_pin=4, gnd_pin=6)

        MyDevice.J1.rs232.connect(OtherDevice.J2.rs232)
        MyDevice.J1.rs232.connect(OtherDevice.J2.rs232, ground=False)
    """

    _pin_attrs = ("tx", "rx", "gnd")

    def __init__(
        self,
        tx_pin: int | str,
        rx_pin: int | str,
        gnd_pin: int | str | None = None,
        name: str = "RS-232",
    ) -> None:
        super().__init__()
        self._name = name
        # Shield is always drained to the connector backshell at this end,
        # independent of whether the cable carries a separate signal-ground wire.
        sg = ShieldGroup(label="", pins=[], drain=_RS232_BACKSHELL)
        self._sg = sg
        self._tx = Pin(tx_pin, f"{name} Out")
        self._rx = Pin(rx_pin, f"{name} In")
        self._gnd: Pin | None = None
        pins: list[Pin] = [self._tx, self._rx]
        if gnd_pin is not None:
            self._gnd = Pin(gnd_pin, f"{name} GND")
            pins.append(self._gnd)
        for p in pins:
            p.shield_group = sg
            sg.pins.append(p)

    def connect(
        self,
        other: RS232,
        *,
        ground: bool = True,
        notes: str = "",
        drain: DrainSpec | object = _UNSET,
        drain_remote: DrainSpec | object = _UNSET,
    ) -> PortConnection:
        """Cross-connect: self.TX → other.RX and self.RX → other.TX."""
        seg_tx = self._tx.connect(other._rx)
        seg_tx.port_order = 0
        seg_rx = self._rx.connect(other._tx)
        seg_rx.port_order = 1
        self._sg.drain_remote = resolve_drain(drain_remote) if drain_remote is not _UNSET else _RS232_BACKSHELL
        other._sg.drain_remote = resolve_drain(drain) if drain is not _UNSET else _RS232_BACKSHELL
        if drain is not _UNSET:
            self._sg.drain = resolve_drain(drain)
        if drain_remote is not _UNSET:
            other._sg.drain = resolve_drain(drain_remote)
        gnd_seg = None
        if ground and self._gnd is not None and other._gnd is not None:
            gnd_seg = self._gnd.connect(other._gnd)
            gnd_seg.port_order = 2
            if notes:
                gnd_seg.notes = notes
        elif notes:
            seg_rx.notes = notes
        segments = [seg_tx, seg_rx]
        if gnd_seg is not None:
            segments.append(gnd_seg)
        return PortConnection(
            primary_segment=seg_rx,
            local_sg=self._sg,
            remote_sg=other._sg,
            gnd_segment=gnd_seg,
            segments=segments,
        )

    def __rshift__(self, other: RS232) -> PortBuilder:
        return PortBuilder(self.connect(other))

    @property
    def tx(self) -> Pin:
        return self._tx

    @property
    def rx(self) -> Pin:
        return self._rx

    @property
    def gnd(self) -> Pin | None:
        return self._gnd


class GPIO(Port):
    """Three-wire analog port: positive (drive), signal (sense), ground reference.

    Shielded by default. ``connect()`` matches pins by role:
    positive↔positive, signal↔signal, ground↔ground.

    Args:
        positive_pin: excitation / drive pin number.
        signal_pin: measurement / sensor return pin number.
        ground_pin: ground reference pin number.
        name: label prefix.
        shielded: wrap pins in a ShieldGroup (default ``True``).

    Usage::

        class Sensor(Component):
            output = GPIO("Or", "Gr", "Bl", name="Position")

        class Reader(Component):
            class J1(Connector):
                gp1 = GPIO(18, 19, 20, name="GP1")

        Reader.J1.gp1.connect(sensor_inst.output)
    """

    _pin_attrs = ("positive", "signal", "ground")

    def __init__(
        self,
        positive_pin: int | str,
        signal_pin: int | str,
        ground_pin: int | str,
        name: str = "GPIO",
        shielded: bool = True,
    ) -> None:
        super().__init__()
        self._name = name
        self._positive = Pin(positive_pin, f"{name} Positive")
        self._signal = Pin(signal_pin, name)
        self._ground = Pin(ground_pin, f"{name} Ground")
        self._sg: ShieldGroup | None = None
        if shielded:
            sg = ShieldGroup(label="", pins=[])
            self._sg = sg
            for p in (self._positive, self._signal, self._ground):
                p.shield_group = sg
                sg.pins.append(p)

    def __rshift__(self, other: GPIO) -> PortBuilder:
        return PortBuilder(self.connect(other))

    def connect(
        self,
        other: GPIO,
        notes: str = "",
        drain: DrainSpec | object = _UNSET,
        drain_remote: DrainSpec | object = _UNSET,
        **_,
    ) -> PortConnection:
        """Connect positive↔positive, signal↔signal, ground↔ground.

        Args:
            drain: drain endpoint at the local end. ``True`` = local ground,
                ``False``/``None`` = floating, or an explicit ``WireEndpoint``.
            drain_remote: drain endpoint at the remote end (same encoding).
        """
        seg_positive = self._positive.connect(other._positive)
        seg_signal = self._signal.connect(other._signal)
        seg = self._ground.connect(other._ground)
        if notes:
            seg.notes = notes
        if drain is not _UNSET:
            if self._sg is not None:
                self._sg.drain = resolve_drain(drain)
            if other._sg is not None:
                other._sg.drain_remote = resolve_drain(drain)
        if drain_remote is not _UNSET:
            if self._sg is not None:
                self._sg.drain_remote = resolve_drain(drain_remote)
            if other._sg is not None:
                other._sg.drain = resolve_drain(drain_remote)
        return PortConnection(
            primary_segment=seg,
            local_sg=self._sg,
            remote_sg=other._sg,
            segments=[seg_positive, seg_signal, seg],
        )

    @property
    def positive(self) -> Pin:
        return self._positive

    @property
    def signal(self) -> Pin:
        return self._signal

    @property
    def ground(self) -> Pin:
        return self._ground


class ARINC429(Port):
    """Shielded unidirectional ARINC 429 differential pair (A and B wires).

    ``direction`` must be ``"in"`` or ``"out"``. Connecting two ports with the
    same direction raises ``ValueError``.

    Usage::

        class MyLRU(Component):
            class J1(Connector):
                arinc_in = ARINC429(48, 67, "in", name="ARINC 429 In 1")
                arinc_out = ARINC429(50, 68, "out", name="ARINC 429 Out 1")

        MyLRU.J1.arinc_out >> OtherLRU.J2.arinc_in
    """

    _pin_attrs = ("a", "b")

    def __init__(
        self,
        a_pin: int | str,
        b_pin: int | str,
        direction: Literal["in", "out"],
        name: str = "ARINC 429",
    ) -> None:
        super().__init__()
        if direction not in ("in", "out"):
            raise ValueError(f"direction must be 'in' or 'out', got {direction!r}")
        self._direction = direction
        self._name = name
        sg = ShieldGroup(label="", pins=[], drain=_ARINC_BACKSHELL)
        self._sg = sg
        self._a = Pin(a_pin, f"{name} A")
        self._b = Pin(b_pin, f"{name} B")
        for p in (self._a, self._b):
            p.shield_group = sg
            sg.pins.append(p)

    def connect(
        self,
        other: "ARINC429",
        *,
        notes: str = "",
        drain: DrainSpec | object = _UNSET,
        drain_remote: DrainSpec | object = _UNSET,
        **_,
    ) -> PortConnection:
        if self._direction == other._direction:
            raise ValueError(f"ARINC 429 requires one 'in' and one 'out' port, but both are {self._direction!r}")
        seg = self._a.connect(other._a)
        seg_b = self._b.connect(other._b)
        if notes:
            seg.notes = notes
        self._sg.drain_remote = resolve_drain(drain_remote) if drain_remote is not _UNSET else _ARINC_BACKSHELL
        other._sg.drain_remote = resolve_drain(drain) if drain is not _UNSET else _ARINC_BACKSHELL
        if drain is not _UNSET:
            self._sg.drain = resolve_drain(drain)
        if drain_remote is not _UNSET:
            other._sg.drain = resolve_drain(drain_remote)
        return PortConnection(primary_segment=seg, local_sg=self._sg, remote_sg=other._sg, segments=[seg, seg_b])

    def __rshift__(self, other: "ARINC429") -> PortBuilder:
        return PortBuilder(self.connect(other))


class DifferentialPair(Port):
    """Shielded two-wire differential pair.

    This models interfaces where the same physical pair may be configured as
    RS-485, RS-422, or another balanced A/B signal. ``connect()`` wires A↔A and
    B↔B and puts both conductors in one shield group.

    Usage::

        class MyLRU(Component):
            class J1(Connector):
                serial_1 = DifferentialPair(10, 11, name="RS-485/422 1")

        MyLRU.J1.serial_1 >> OtherLRU.J2.serial_1
    """

    _pin_attrs = ("a", "b")

    def __init__(
        self,
        a_pin: int | str,
        b_pin: int | str,
        name: str = "Differential Pair",
    ) -> None:
        super().__init__()
        self._name = name
        sg = ShieldGroup(label="", pins=[], drain=_DIFFERENTIAL_PAIR_BACKSHELL)
        self._sg = sg
        self._a = Pin(a_pin, f"{name} A")
        self._b = Pin(b_pin, f"{name} B")
        for p in (self._a, self._b):
            p.shield_group = sg
            sg.pins.append(p)

    def connect(
        self,
        other: "DifferentialPair",
        *,
        notes: str = "",
        drain: DrainSpec | object = _UNSET,
        drain_remote: DrainSpec | object = _UNSET,
        **_,
    ) -> PortConnection:
        segments = [self._a.connect(other._a), self._b.connect(other._b)]
        for order, seg in enumerate(segments):
            seg.port_order = order
        if notes:
            segments[0].notes = notes
        self._sg.drain_remote = (
            resolve_drain(drain_remote) if drain_remote is not _UNSET else _DIFFERENTIAL_PAIR_BACKSHELL
        )
        other._sg.drain_remote = resolve_drain(drain) if drain is not _UNSET else _DIFFERENTIAL_PAIR_BACKSHELL
        if drain is not _UNSET:
            self._sg.drain = resolve_drain(drain)
        if drain_remote is not _UNSET:
            other._sg.drain = resolve_drain(drain_remote)
        return PortConnection(primary_segment=segments[0], local_sg=self._sg, remote_sg=other._sg, segments=segments)

    def __rshift__(self, other: "DifferentialPair") -> PortBuilder:
        return PortBuilder(self.connect(other))

    @property
    def a(self) -> Pin:
        return self._a

    @property
    def b(self) -> Pin:
        return self._b


class HSDB(Port):
    """Shielded bidirectional Garmin High-Speed Data Bus.

    Each port contains TX and RX differential pairs in one shield group.
    ``connect()`` cross-connects TX to RX in both directions.

    Usage::

        class GTX45R(Component):
            class P3252(Connector):
                hsdb_1 = HSDB(6, 1, 7, 2, name="HSDB 1")
    """

    _pin_attrs = ("tx_a", "tx_b", "rx_a", "rx_b")

    def __init__(
        self,
        tx_a: int | str,
        tx_b: int | str,
        rx_a: int | str,
        rx_b: int | str,
        name: str = "HSDB",
    ) -> None:
        super().__init__()
        self._name = name
        sg = ShieldGroup(label="", pins=[], drain=_HSDB_BACKSHELL)
        self._sg = sg
        self._tx_a = Pin(tx_a, f"{name} TX A")
        self._tx_b = Pin(tx_b, f"{name} TX B")
        self._rx_a = Pin(rx_a, f"{name} RX A")
        self._rx_b = Pin(rx_b, f"{name} RX B")
        for p in (self._tx_a, self._tx_b, self._rx_a, self._rx_b):
            p.shield_group = sg
            sg.pins.append(p)

    def connect(
        self,
        other: HSDB,
        *,
        notes: str = "",
        drain: DrainSpec | object = _UNSET,
        drain_remote: DrainSpec | object = _UNSET,
        **_,
    ) -> PortConnection:
        segments = [
            self._tx_a.connect(other._rx_a),
            self._tx_b.connect(other._rx_b),
            self._rx_a.connect(other._tx_a),
            self._rx_b.connect(other._tx_b),
        ]
        for order, seg in enumerate(segments):
            seg.port_order = order
        if notes:
            segments[-1].notes = notes
        self._sg.drain_remote = resolve_drain(drain_remote) if drain_remote is not _UNSET else _HSDB_BACKSHELL
        other._sg.drain_remote = resolve_drain(drain) if drain is not _UNSET else _HSDB_BACKSHELL
        if drain is not _UNSET:
            self._sg.drain = resolve_drain(drain)
        if drain_remote is not _UNSET:
            other._sg.drain = resolve_drain(drain_remote)
        return PortConnection(
            primary_segment=segments[-1],
            local_sg=self._sg,
            remote_sg=other._sg,
            segments=segments,
        )

    def __rshift__(self, other: HSDB) -> PortBuilder:
        return PortBuilder(self.connect(other))

    @property
    def tx_a(self) -> Pin:
        return self._tx_a

    @property
    def tx_b(self) -> Pin:
        return self._tx_b

    @property
    def rx_a(self) -> Pin:
        return self._rx_a

    @property
    def rx_b(self) -> Pin:
        return self._rx_b


class Thermocouple(Port):
    """Two-wire thermocouple connection: High (yellow) and Low (red).

    Default gauge is 20. ``connect()`` wires high↔high with yellow wire and
    low↔low with red wire.

    Usage::

        class GEA24(Component):
            class J241(Connector):
                egt1 = Thermocouple(25, 13, "EGT 1")

        # creates "EGT 1 High" on pin 25 (yellow) and "EGT 1 Low" on pin 13 (red)
        gea24.J241.egt1 >> egt1_probe.leads
    """

    _pin_attrs = ("high", "low")

    def __init__(
        self,
        high_pin: int | str,
        low_pin: int | str,
        name: str = "Thermocouple",
        gauge: int | str = 20,
    ) -> None:
        super().__init__()
        self._name = name
        self._gauge = gauge
        self._high = Pin(high_pin, f"{name} High")
        self._low = Pin(low_pin, f"{name} Low")
        sg = ShieldGroup(label="", pins=[], cable_only=True)
        self._sg = sg
        for p in (self._high, self._low):
            p.shield_group = sg
            sg.pins.append(p)

    def connect(self, other: "Thermocouple", *, notes: str = "", **_) -> PortConnection:
        seg = self._high.connect(other._high, gauge=self._gauge, color="Y")
        seg_low = self._low.connect(other._low, gauge=self._gauge, color="R")
        if notes:
            seg.notes = notes
        return PortConnection(primary_segment=seg, segments=[seg, seg_low])

    def __rshift__(self, other: "Thermocouple") -> PortBuilder:
        return PortBuilder(self.connect(other))
