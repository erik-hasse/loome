from __future__ import annotations

import copy
import itertools
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Self

from ._internal.names import default_signal_name
from ._internal.source import SourceLocation, connection_source

if TYPE_CHECKING:
    from .connectors import ConnectorFace
    from .disconnects import DisconnectPin

# Also accepts a Pin instance — that pin becomes the drain connection point.
DrainSpec = Literal["block", "ground"] | None

WireColor = Literal[
    "",  # auto (default)
    "W",  # White  → medium gray
    "R",  # Red
    "B",  # Black
    "N",  # Black (Noir — common in aviation docs)
    "BL",  # Blue
    "OR",  # Orange
    "Y",  # Yellow
    "GN",  # Green
    "GR",  # Gray
    "PK",  # Pink
    "VT",  # Violet
]


# ── terminals ──────────────────────────────────────────────────────────────
#
# Terminal subclasses are endpoints a wire runs *to* — they render as a symbol
# (ground triangle, off-page chevron, fuse/CB box, bus-bar stripe) rather than
# as a pin inside a component block. `display_name()` is the single source of
# truth for the text shown next to the symbol. Adding a new Terminal subclass
# and teaching the renderer to draw its symbol is the standard extension path
# (see README: diodes, bus bars, relays).


@dataclass
class Terminal:
    """Base class for symbol-rendered wire endpoints."""

    id: str
    _connections: list["WireSegment"] = field(default_factory=list, init=False, repr=False)

    def display_name(self) -> str:
        return self.id

    def connect(
        self,
        other: "WireEndpoint",
        wire_id: str = "",
        gauge: int | str = 22,
        color: WireColor = "",
        *,
        shielded: bool = False,
        notes: str = "",
        system: str | None = None,
        conductor_id: str | None = None,
        **kwargs,
    ) -> "WireSegment":
        return _connect_endpoints(
            self,
            other,
            wire_id=wire_id,
            gauge=gauge,
            color=color,
            shielded=shielded,
            notes=notes,
            system=system,
            conductor_id=conductor_id,
            **kwargs,
        )

    def __rshift__(self, other: "WireEndpoint") -> "WireBuilder":
        return WireBuilder(self.connect(other))


@dataclass
class GroundSymbol(Terminal):
    label: str = "GND"
    style: Literal["filled", "open", "earth"] = "filled"
    local: bool = False  # auto-created per-pin ground (skip wire-ID assignment)

    def display_name(self) -> str:
        return self.label


@dataclass
class OffPageReference(Terminal):
    label: str = ""

    def display_name(self) -> str:
        return self.label or self.id


@dataclass
class _ProtectiveDevice(Terminal):
    """The device itself is its protected output for compatibility with existing specs."""

    name: str = ""
    amps: int | float = 0
    _supply: SupplyTerminal | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def supply(self) -> SupplyTerminal:
        if self._supply is None:
            self._supply = SupplyTerminal(self)
        return self._supply

    def display_name(self) -> str:
        return f"{self.name or self.id} {self.amps}A"


class Fuse(_ProtectiveDevice):
    """Fuse with an optional separate supply connection."""


class CircuitBreaker(_ProtectiveDevice):
    """Circuit breaker with an optional separate supply connection."""


@dataclass(init=False)
class SupplyTerminal(Terminal):
    """Input of a fuse or breaker. Access it through the device's supply property."""

    device: Fuse | CircuitBreaker = field(repr=False, compare=False)

    def __init__(self, device: Fuse | CircuitBreaker):
        super().__init__(f"{type(device).__name__}.{device.id}.supply")
        self.device = device

    def display_name(self) -> str:
        return f"{self.device.name or self.device.id} supply"


@dataclass
class ShieldDrainTerminal(Terminal):
    """Internal placeholder terminal on a shield drain pin.

    Created by Shield.__init__ when ``drain`` or ``drain_remote`` is a Pin.
    Keeps the drain pin visible in the layout without appearing as a normal wire end.
    """

    return_group: ShieldGroup | None = field(default=None, repr=False, compare=False)

    def display_name(self) -> str:
        return ""


@dataclass
class BusBar(Terminal):
    """A named aircraft_power_2 or ground rail that accepts many wire taps.

    Reserved as a first-class Terminal so the renderer can draw a thick
    horizontal bar with labeled tap points instead of stubbing every wire
    into an ``OffPageReference``.
    """

    label: str = ""

    def display_name(self) -> str:
        return self.label or self.id


# ── protective-device containers ───────────────────────────────────────────
#
# Grouping objects for harness organization and the fuse schedule. Not
# Terminals — they don't sit on a wire. The bundle renderer will eventually
# grow support for attaching one of these to a breakout as a single unit;
# until then they're consumed only by the BoM / fuse-schedule output.


class FuseBlock:
    """Holds a set of ``Fuse``s in numbered positions (e.g. an ATO block).

    Subclass and declare ``Fuse`` class attributes for a declarative style::

        class AvionicsFuseBlock(FuseBlock):
            G5    = Fuse("G5",    amps=5)
            GAD27 = Fuse("GAD27", amps=2)

    Or use the imperative style for one-offs::

        fb = FuseBlock("FB1", label="Main Panel Block")
        fb.place(1, some_fuse)
    """

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for attr_name, val in vars(cls).items():
            if isinstance(val, Fuse) and not val.name:
                val.name = attr_name

    def __init__(self, id: str | None = None, label: str = ""):
        self.id = id or type(self).__name__
        self.label = label or self.id
        self.positions: dict[int | str, Fuse] = {}
        for cls in reversed(type(self).__mro__):
            if not (isinstance(cls, type) and issubclass(cls, FuseBlock)):
                continue
            for attr_name, val in vars(cls).items():
                if isinstance(val, Fuse):
                    fuse = copy.copy(val)
                    fuse._connections = []
                    fuse._supply = None
                    setattr(self, attr_name, fuse)
                    self.positions[attr_name] = fuse

    def place(self, position: int | str, fuse: "Fuse") -> "Fuse":
        self.positions[position] = fuse
        return fuse


@dataclass
class CBBusBar:
    """A bus bar of ``CircuitBreaker``s declared as class attributes.

    ``CircuitBreakerBank`` remains available as a compatibility alias.
    Subclasses use the same declarative style as ``FuseBlock``::

        class MainBus(CBBusBar):
            landing = CircuitBreaker("Landing Lights", amps=10)
            pitot = CircuitBreaker("Pitot Heat", amps=15)

    Each bus-bar instance receives its own copies of the declared breakers.
    """

    id: str | None = None
    label: str = ""
    bus: "BusBar | None" = None
    positions: dict[int | str, "CircuitBreaker"] = field(default_factory=dict)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for attr_name, val in vars(cls).items():
            if isinstance(val, CircuitBreaker) and not val.name:
                val.name = attr_name

    def __post_init__(self) -> None:
        self.id = self.id or type(self).__name__
        self.label = self.label or self.id
        for cls in reversed(type(self).__mro__):
            if not (isinstance(cls, type) and issubclass(cls, CBBusBar)):
                continue
            for attr_name, val in vars(cls).items():
                if isinstance(val, CircuitBreaker):
                    if attr_name in self.positions:
                        setattr(self, attr_name, self.positions[attr_name])
                        continue
                    breaker = copy.copy(val)
                    breaker._connections = []
                    breaker._supply = None
                    setattr(self, attr_name, breaker)
                    self.positions[attr_name] = breaker

    def place(self, position: int | str, breaker: "CircuitBreaker") -> "CircuitBreaker":
        self.positions[position] = breaker
        return breaker


# Compatibility name for the original API.
CircuitBreakerBank = CBBusBar


# ── splices ────────────────────────────────────────────────────────────────


@dataclass
class SpliceNode:
    id: str
    label: str = ""
    _connections: list[WireSegment] = field(default_factory=list, repr=False)

    def connect(
        self,
        other: WireEndpoint,
        wire_id: str = "",
        gauge: int | str = 22,
        color: WireColor = "",
        *,
        system: str | None = None,
        conductor_id: str | None = None,
        **kwargs,
    ) -> WireSegment:
        return _connect_endpoints(
            self,
            other,
            wire_id=wire_id,
            gauge=gauge,
            color=color,
            system=system,
            conductor_id=conductor_id,
            **kwargs,
        )

    def __rshift__(self, other: WireEndpoint) -> "WireBuilder":
        return WireBuilder(self.connect(other))


# ── shields ────────────────────────────────────────────────────────────────

_lgnd_counter = itertools.count()


def resolve_drain(value) -> "WireEndpoint | None":
    """Normalize a drain specification.

    ``"block"``  → new open-triangle GroundSymbol.
    ``"ground"`` → new three-line earth GroundSymbol.
    Pin         → returned as-is; Shield.__init__ creates the drain connection.
    ``None``     → ``None`` (floating, no drain).
    """
    if value == "block":
        return GroundSymbol(id=f"_lgnd_{next(_lgnd_counter)}", label="GND", style="open")
    if value == "ground":
        return GroundSymbol(id=f"_lgnd_{next(_lgnd_counter)}", label="GND", style="earth")
    # Pin instance — returned directly; caller handles connection setup.
    if hasattr(value, "_connections"):
        return value
    return None


@dataclass
class ShieldGroup:
    """A set of wires that share a common shield (e.g. a shielded twisted pair)."""

    label: str
    pins: list["Pin"]  # class-level pins whose connections are in this shield
    segments: list["WireSegment"] = field(default_factory=list)  # connection-level segments
    drain: "WireEndpoint | None" = None  # drain at source/near end (None = floating)
    drain_remote: "WireEndpoint | None" = None  # drain at remote end (None = floating)
    single_oval: bool = False  # draw only the left/near oval (e.g. CAN bus)
    wire_id: str = field(default="", init=False, repr=False, compare=False)
    cable_only: bool = False  # group pins for layout but skip oval/palette (twisted pairs, etc.)
    marked: bool = True
    single_cable: bool = False
    return_path: bool = False


_active_shield_stack: ContextVar[tuple[ShieldGroup, ...]] = ContextVar("shield_stack", default=())


# ── system (wire-ID grouping) ──────────────────────────────────────────────


_active_system_stack: ContextVar[tuple[str, ...]] = ContextVar("system_stack", default=())


class System:
    """Context manager that tags wire segments with a system code.

    Usage::

        with System("AVI"):
            gsu25.J251.aircraft_power_1 >> avionics_block.GSU25

    System code becomes the ``XXX`` prefix of auto-generated wire IDs. Per-wire
    overrides via ``.system("PWR")`` on the builder or ``connect(system=...)``
    take precedence over the active context.
    """

    def __init__(self, code: str) -> None:
        if not code or not code.replace("_", "").isalnum() or len(code) > 4:
            raise ValueError(f"System code must be 1-4 alphanumeric chars, got {code!r}")
        self.code = code

    def __enter__(self) -> "System":
        _active_system_stack.set((*_active_system_stack.get(), self.code))
        return self

    def __exit__(self, *_) -> None:
        _active_system_stack.set(_active_system_stack.get()[:-1])


def current_system() -> str | None:
    return _active_system_stack.get()[-1] if _active_system_stack.get() else None


def _append_connection(endpoint: object, seg: "WireSegment") -> None:
    connections = getattr(endpoint, "_connections", None)
    if connections is not None and not any(existing is seg for existing in connections):
        connections.append(seg)


def _endpoint_shield_group(endpoint: object) -> "ShieldGroup | None":
    sg = getattr(endpoint, "shield_group", None)
    return sg if isinstance(sg, ShieldGroup) else None


def _connect_endpoints(
    end_a: "WireEndpoint",
    end_b: "WireEndpoint",
    wire_id: str = "",
    gauge: int | str = 22,
    color: WireColor = "",
    *,
    shielded: bool = False,
    notes: str = "",
    system: str | None = None,
    **kwargs,
) -> "WireSegment":
    seg = WireSegment(
        wire_id=wire_id,
        gauge=gauge,
        color=color,
        end_a=end_a,
        end_b=end_b,
        shielded=shielded,
        notes=notes,
        system=system if system is not None else current_system(),
        end_a_shield_group=_endpoint_shield_group(end_a),
        end_b_shield_group=_endpoint_shield_group(end_b),
        **kwargs,
    )
    if _active_shield_stack.get():
        sg = _active_shield_stack.get()[-1]
        sg.segments.append(seg)
        seg.shielded = True
        seg.shield_group = sg
    _append_connection(end_a, seg)
    _append_connection(end_b, seg)
    return seg


def _attach_drain_pin(pin: "Pin", sg: "ShieldGroup") -> None:
    """Connect a drain Pin to a ShieldDrainTerminal so it appears in the layout.

    Also marks the pin with ``_drain_for`` so ordering and rendering can identify it.
    """
    sdt = ShieldDrainTerminal(id=f"_sd_{next(_lgnd_counter)}", return_group=sg if sg.return_path else None)
    seg = WireSegment(wire_id="", gauge="", color="", end_a=pin, end_b=sdt)
    pin._connections.append(seg)
    pin._drain_for = sg


class Shield:
    """Connection-level shield context manager.

    Wraps ``connect()`` calls to group the resulting wire segments under a single
    shield foil. Supports optional drain terminals on either or both ends.
    Use single_cable=True for a fan-out whose first conductor defines the route.

    Usage::

        with Shield(drain=gnd) as oat_shield:
            gsu25.J252.oat_probe_power.connect(gtp59.oat_probe_power)
            gsu25.J252.oat_probe_high.connect(gtp59.oat_probe_high)
    """

    def __init__(
        self,
        drain=None,
        drain_remote=None,
        label: str = "",
        *,
        marked: bool = True,
        single_cable: bool = False,
        return_path: bool = False,
    ) -> None:
        if return_path and not (isinstance(drain, Pin) and isinstance(drain_remote, Pin) and drain is not drain_remote):
            raise ValueError("A shield return requires two distinct drain pins")
        self._sg = ShieldGroup(
            single_cable=single_cable,
            return_path=return_path,
            label=label,
            pins=[],
            marked=marked,
            drain=resolve_drain(drain),
            drain_remote=resolve_drain(drain_remote),
        )
        if hasattr(drain, "_connections"):
            _attach_drain_pin(drain, self._sg)
        if hasattr(drain_remote, "_connections"):
            _attach_drain_pin(drain_remote, self._sg)

    def __enter__(self) -> "Shield":
        _active_shield_stack.set((*_active_shield_stack.get(), self._sg))
        return self

    def __exit__(self, *_) -> None:
        _active_shield_stack.set(_active_shield_stack.get()[:-1])

    @property
    def group(self) -> ShieldGroup:
        return self._sg


def _validate_identity(value: str | None, parameter: str) -> None:
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ValueError(f"{parameter} must be a non-blank string")


# ── wires ──────────────────────────────────────────────────────────────────


@dataclass
class WireSegment:
    _assigned_wire_id: tuple[str | None, str] = field(default=(None, ""), init=False, repr=False, compare=False)
    _projected_from: WireSegment | None = field(default=None, init=False, repr=False, compare=False)
    wire_id: str
    gauge: int | str
    color: str
    end_a: WireEndpoint
    end_b: WireEndpoint
    shielded: bool = False
    notes: str = ""
    system: str | None = None
    shield_group: "ShieldGroup | None" = field(default=None, repr=False)
    end_a_shield_group: "ShieldGroup | None" = field(default=None, repr=False)
    end_b_shield_group: "ShieldGroup | None" = field(default=None, repr=False)
    port_order: int | None = field(default=None, repr=False)
    disconnect_pin: "DisconnectPin | None" = field(default=None, repr=False)
    conductor_id: str | None = field(default=None, kw_only=True)
    _source: SourceLocation | None = field(default_factory=connection_source, kw_only=True, repr=False, compare=False)

    def __post_init__(self) -> None:
        _validate_identity(self.conductor_id, "conductor_id")

    @property
    def label(self) -> str:
        return "".join(str(p) for p in [self.wire_id, self.gauge, self.color] if p).strip()

    @property
    def effective_color(self) -> str:
        """The wire's color code, defaulting to R for power feeds and B for grounds.

        Falls back to the explicit ``color`` attribute when set; otherwise looks
        across the connected electrical node — Fuse / CircuitBreaker → ``"R"``,
        GroundSymbol → ``"B"`` — and returns ``"W"`` when neither applies.
        Pins, splices, and bus bars propagate the automatic color, so a jumper
        fed by a fuse is red too. Shared by the BoM and renderer so a wire's
        color is decided in one place.
        """
        return self._color_for(None)

    def _color_for(self, adjacency: Mapping[int, tuple[WireSegment, ...]] | None) -> str:
        if self.color:
            return self.color
        pending = [self]
        seen: set[int] = set()
        fallback = "W"
        while pending:
            segment = pending.pop()
            for endpoint in (segment.end_a, segment.end_b):
                if id(endpoint) in seen:
                    continue
                seen.add(id(endpoint))
                if isinstance(endpoint, (_ProtectiveDevice, SupplyTerminal)):
                    return "R"
                if isinstance(endpoint, GroundSymbol):
                    fallback = "B"
                elif isinstance(endpoint, (Pin, SpliceNode, BusBar)):
                    pending.extend(endpoint._connections if adjacency is None else adjacency.get(id(endpoint), ()))
        return fallback


# ── pins ───────────────────────────────────────────────────────────────────


@dataclass
class Pin:
    number: int | str
    signal_name: str = ""
    _attr_name: str = field(default="", repr=False)
    _connector_class: type | None = field(default=None, repr=False)
    _component_class: type | None = field(default=None, repr=False)
    _connector: object | None = field(default=None, repr=False)
    _component: object | None = field(default=None, repr=False)
    _connections: list[WireSegment] = field(default_factory=list, repr=False)
    shield_group: "ShieldGroup | None" = field(default=None, repr=False)
    _can_terminated: bool = field(default=False, repr=False)
    disconnect_pins: list["DisconnectPin"] = field(default_factory=list, repr=False)
    _drain_for: "ShieldGroup | None" = field(default=None, repr=False)

    def local_ground(self, label: str = "") -> None:
        comp = self._component
        owner = comp.label if comp is not None else (self._component_class.__name__ if self._component_class else "?")
        owner_connector = self._connector or self._connector_class
        conn = owner_connector._connector_name if owner_connector is not None else ""
        slot = f"{conn}.{self.number}" if conn else str(self.number)
        sym = GroundSymbol(id=f"lgnd_{owner}_{slot}", label=label, style="open", local=True)
        self.connect(sym)

    def connect(
        self,
        other: WireEndpoint,
        wire_id: str = "",
        gauge: int | str = 22,
        color: WireColor = "",
        *,
        shielded: bool = False,
        notes: str = "",
        system: str | None = None,
        conductor_id: str | None = None,
    ) -> WireSegment:
        return _connect_endpoints(
            self,
            other,
            wire_id=wire_id,
            gauge=gauge,
            color=color,
            shielded=shielded,
            notes=notes,
            system=system,
            conductor_id=conductor_id,
        )

    def __rshift__(self, other: "WireEndpoint") -> "WireBuilder":
        return WireBuilder(self.connect(other))


WireEndpoint = Pin | SpliceNode | Terminal


class WireBuilder:
    """Fluent modifier returned by ``pin >> other``."""

    def __init__(self, segment: WireSegment) -> None:
        self._seg = segment

    def gauge(self, value: int | str) -> "WireBuilder":
        self._seg.gauge = value
        return self

    def color(self, value: WireColor) -> "WireBuilder":
        self._seg.color = value
        return self

    def wire_id(self, value: str) -> "WireBuilder":
        self._seg.wire_id = value
        return self

    def conductor_id(self, value: str) -> "WireBuilder":
        _validate_identity(value, "conductor_id")
        self._seg.conductor_id = value
        return self

    def notes(self, value: str) -> "WireBuilder":
        self._seg.notes = value
        return self

    def system(self, value: str) -> "WireBuilder":
        self._seg.system = value
        return self


# ── connectors / components ────────────────────────────────────────────────


class Connector:
    face: ConnectorFace | None = None
    _component_class: type | None = None
    _connector_name: str = ""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for attr_name, val in vars(cls).items():
            if isinstance(val, Pin) and not val._attr_name:
                val._attr_name = attr_name
                val._connector_class = cls
                if not val.signal_name:
                    val.signal_name = default_signal_name(attr_name)

    def __init__(self):
        self._pins: dict[int | str, Pin] = {}
        for cls in reversed(type(self).__mro__):
            if not (isinstance(cls, type) and issubclass(cls, Connector)):
                continue
            for attr_name, val in vars(cls).items():
                if isinstance(val, Pin):
                    pin = copy.copy(val)
                    pin._connections = []
                    pin.disconnect_pins = []
                    pin._connector = self
                    pin._connector_class = type(self)
                    setattr(self, attr_name, pin)
                    self._pins[pin.number] = pin

    def __getitem__(self, number: int | str) -> Pin:
        return self._pins[number]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


class Component:
    face: ConnectorFace | None = None  # Direct pins only, excluding nested connectors.
    render: bool = True  # set False on a subclass or instance to hide from schematic
    system: str | None = None  # class-level default system code (overridden by ctor kwarg)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for attr_name, val in vars(cls).items():
            if isinstance(val, type) and issubclass(val, Connector) and val is not Connector:
                val._component_class = cls
                val._connector_name = attr_name
                # Walk MRO so pins inherited from Connector base classes (e.g. a
                # shared _BaseJ281) pick up component/connector tagging too.
                tagged: set[str] = set()
                for c in val.__mro__:
                    if not (isinstance(c, type) and issubclass(c, Connector)):
                        continue
                    for pin_name, pin_val in vars(c).items():
                        if isinstance(pin_val, Pin) and pin_name not in tagged:
                            tagged.add(pin_name)
                            pin_val._component_class = cls
                            pin_val._connector_class = val
                            pin_val._attr_name = pin_name
                            if not pin_val.signal_name:
                                pin_val.signal_name = default_signal_name(pin_name)
            elif isinstance(val, Pin) and not val._attr_name:
                val._attr_name = attr_name
                val._component_class = cls
                if not val.signal_name:
                    val.signal_name = default_signal_name(attr_name)

    def __init__(
        self,
        label: str | None = None,
        *,
        render: bool | None = None,
        system: str | None = None,
        stable_id: str | None = None,
    ):
        _validate_identity(stable_id, "stable_id")
        self.stable_id = stable_id
        self.label = label or type(self).__name__
        if render is not None:
            self.render = render
        # Explicit ctor kwarg wins; otherwise fall back to the class-level
        # ``system`` attribute (e.g. ``class GMU11(Component): system = "AD"``).
        self._system: str | None = system if system is not None else type(self).system
        self._connectors: dict[str, Connector] = {}
        self._direct_pins: dict[str, Pin] = {}
        self._direct_pins_by_number: dict[int | str, Pin] = {}
        for cls in reversed(type(self).__mro__):
            if not (isinstance(cls, type) and issubclass(cls, Component)):
                continue
            for attr_name, val in vars(cls).items():
                if isinstance(val, type) and issubclass(val, Connector) and val is not Connector:
                    conn = val()
                    conn._component = self
                    conn._connector_name = attr_name
                    for pin_val in vars(conn).values():
                        if isinstance(pin_val, Pin):
                            pin_val._component = self
                            pin_val._component_class = type(self)
                    setattr(self, attr_name, conn)
                    self._connectors[attr_name] = conn
                elif isinstance(val, Pin):
                    pin = copy.copy(val)
                    pin._connections = []
                    pin.disconnect_pins = []
                    pin._component = self
                    setattr(self, attr_name, pin)
                    self._direct_pins[attr_name] = pin
                    self._direct_pins_by_number[pin.number] = pin

    def __getitem__(self, number: int | str) -> Pin:
        return self._direct_pins_by_number[number]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass
