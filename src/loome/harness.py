from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import InitVar, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Generator, NamedTuple

if TYPE_CHECKING:
    from .wire_ids import WireIdAssignment

from ._internal.attachments import AttachmentEndpoint, describe_attachment_target
from ._internal.class_wiring import ClassWiring
from ._internal.endpoints import endpoint_description, segment_fingerprint
from ._internal.nets import NetIndex
from ._internal.shields import segment_shield_groups
from ._internal.source import LocatedError
from .bundles import Attachment, Bundle, BundleSizing, resolve_route
from .buses import CanBusLine
from .disconnects import Disconnect
from .lengths import LengthPolicy
from .model import (
    CircuitBreaker,
    CircuitBreakerBank,
    Component,
    Connector,
    Fuse,
    FuseBlock,
    GroundSymbol,
    OffPageReference,
    Pin,
    Shield,
    ShieldDrainTerminal,
    ShieldGroup,
    SpliceNode,
    SupplyTerminal,
    Terminal,
    WireEndpoint,
    WireSegment,
)
from .validation import _can_coverage_diagnostics


def _iter_class_pins(cls: type, base_cls: type) -> Generator[tuple[str, Pin], None, None]:
    """Walk the MRO of *cls* most-derived first, yielding (attr_name, Pin) once per name."""
    seen: set[str] = set()
    for c in cls.__mro__:
        if not (isinstance(c, type) and issubclass(c, base_cls)):
            continue
        for attr_name, val in vars(c).items():
            if isinstance(val, Pin) and attr_name not in seen:
                seen.add(attr_name)
                yield attr_name, val


def _append_unique(items: list, item) -> bool:
    if any(existing is item for existing in items):
        return False
    items.append(item)
    return True


def _traversable_terminal(terminal: Terminal, root_terminal_ids: set[int]) -> bool:
    if isinstance(terminal, ShieldDrainTerminal):
        return False
    return not isinstance(terminal, OffPageReference) or id(terminal) in root_terminal_ids


class PinBinding(NamedTuple):
    component: Component
    connector: str | None
    pin: Pin
    effective: Pin


@dataclass(frozen=True)
class ResolvedGraph:
    """Read-only connectivity index. Rebuild after editing the source DSL objects."""

    segments: tuple[WireSegment, ...]
    pins: tuple[PinBinding, ...]
    adjacency: Mapping[int, tuple[WireSegment, ...]]
    instances: Mapping[int, tuple[Pin, ...]]
    extra_endpoints: InitVar[Iterable[WireEndpoint]] = ()
    can_buses: InitVar[Iterable[CanBusLine]] = ()
    ambiguous_segments: tuple[WireSegment, ...] = ()
    shield_returns: Mapping[int, WireSegment] = field(default_factory=dict, repr=False)
    _nets: NetIndex = field(init=False, repr=False, compare=False)

    def __post_init__(self, extra_endpoints: Iterable[WireEndpoint], can_buses: Iterable[CanBusLine]) -> None:
        ambiguous_ids = {id(segment) for segment in self.ambiguous_segments}
        segments = tuple(segment for segment in self.segments if id(segment) not in ambiguous_ids)
        segments += tuple(self.shield_returns.values())
        object.__setattr__(self, "_nets", NetIndex(segments, self.pins, extra_endpoints, can_buses, self.instances))

    def electrical_segments(self, endpoint: WireEndpoint | None = None) -> Iterable[WireSegment]:
        """Substitute the actual shield return for its two drawing stubs."""
        for segment in self.segments if endpoint is None else self.connections_for(endpoint):
            if isinstance(segment.end_b, ShieldDrainTerminal) and segment.end_b.return_group:
                if endpoint is not None and (link := self.shield_returns.get(id(segment.end_b.return_group))):
                    yield link
                continue
            yield segment
        if endpoint is None:
            yield from self.shield_returns.values()

    def require_unambiguous(self) -> None:
        """Reject physical output when several instances could own one declared wire."""
        if self.ambiguous_segments:
            segment = self.ambiguous_segments[0]
            raise LocatedError(
                f"Ambiguous shared class wiring for {segment_fingerprint(segment)}. Define per-instance wiring.",
                source=segment._source,
            )

    def connections_for(self, endpoint: object) -> tuple[WireSegment, ...]:
        return self.adjacency.get(id(endpoint), ())

    def color_for(self, segment: WireSegment) -> str:
        """Infer wire color from active wiring only, respecting instance overrides."""
        if segment.shield_group and self.shield_returns.get(id(segment.shield_group)) is segment:
            return ""
        return segment._color_for(self.adjacency)

    def instances_for(self, endpoint: object) -> tuple[Pin, ...]:
        return self.instances.get(id(endpoint), ())

    def template_for(self, segment: WireSegment) -> WireSegment:
        """Return the declaring segment for an expanded wire."""
        return segment._projected_from or segment

    def net_members(
        self,
        endpoint: WireEndpoint,
        *,
        exclude: Iterable[WireSegment] = (),
        stop_at: Iterable[WireEndpoint] = (),
    ) -> tuple[WireEndpoint, ...]:
        """Return reachable endpoints, including the start and any boundary reached.

        Class fallbacks are represented by their instance pins. Exclusions
        apply to the given wire or all wires expanded from a given template.
        A class-level boundary stops at each of its effective instances.
        An endpoint outside this graph has no members.
        """
        return tuple(
            member
            for node in self._nets.walk(endpoint, exclude, stop_at)
            for member in self._nets.members.get(node, ())
        )

    def path_between(
        self,
        start: WireEndpoint,
        end: WireEndpoint,
        *,
        exclude: Iterable[WireSegment] = (),
        stop_at: Iterable[WireEndpoint] = (),
    ) -> tuple[WireSegment, ...] | None:
        """Return a shortest wire path in traversal order, or None if unreachable.

        An empty path means both endpoints resolve to the same wiring node.
        For CAN, the path uses the endpoint stubs of the modeled bus rail.
        """
        target = self._nets.node_for(end)
        parents = self._nets.walk(start, exclude, stop_at, target)
        if target not in parents:
            return None
        path = []
        while (step := parents[target]) is not None:
            target, segment = step
            path.append(segment)
        return tuple(reversed(path))


@dataclass
class Harness:
    """A collection of components, splices, and terminals wired together.

    ``add()`` is the explicit path; ``autodetect(namespace)`` scans a spec-file
    namespace for harness objects and follows wire connections to collect any
    endpoints that weren't assigned to named variables. ``segments()`` returns
    every wire in the harness, deduplicated across class-level and
    instance-level connections.
    """

    name: str
    length_unit: str = "in"
    default_system: str | None = "GEN"
    components: list[Component] = field(default_factory=list)
    splice_nodes: list[SpliceNode] = field(default_factory=list)
    terminals: list[Terminal] = field(default_factory=list)
    shield_groups: list[ShieldGroup] = field(default_factory=list)
    bundles: list[Bundle] = field(default_factory=list)
    can_buses: list[CanBusLine] = field(default_factory=list)
    fuse_blocks: list[FuseBlock] = field(default_factory=list)
    cb_banks: list[CircuitBreakerBank] = field(default_factory=list)
    disconnects: list[Disconnect] = field(default_factory=list)

    bundle_sizing: BundleSizing | None = field(default=None, kw_only=True)
    length_policy: LengthPolicy = field(default_factory=LengthPolicy, kw_only=True)

    _can_topology_acknowledgments: dict[tuple[int, int | None], str] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _class_wiring: ClassWiring = field(default_factory=ClassWiring, init=False, repr=False, compare=False)
    _wire_id_assignment: WireIdAssignment | None = field(default=None, init=False, repr=False, compare=False)
    _can_pair_ids: dict[tuple[int, int, int], str] = field(default_factory=dict, init=False, repr=False, compare=False)
    _preview_wire_ids: tuple[Path | None, dict[str, tuple[str, str]]] = field(
        default_factory=lambda: (None, {}), init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        for component in self.components:
            self._collect_shield_groups(component)

    # Convenience filtered views (kept as properties so tests and callers
    # can still query by concrete type without pattern-matching the list).
    @property
    def off_page_refs(self) -> list[OffPageReference]:
        return [t for t in self.terminals if isinstance(t, OffPageReference)]

    @property
    def ground_symbols(self) -> list[GroundSymbol]:
        return [t for t in self.terminals if isinstance(t, GroundSymbol)]

    @property
    def fuses(self) -> list[Fuse]:
        return [t for t in self.terminals if isinstance(t, Fuse)]

    @property
    def circuit_breakers(self) -> list[CircuitBreaker]:
        return [t for t in self.terminals if isinstance(t, CircuitBreaker)]

    def location_for(self, device: Fuse | CircuitBreaker) -> str:
        """Return ``"block_id:position"`` for a placed fuse/CB, or ``""``."""
        if isinstance(device, Fuse):
            for block in self.fuse_blocks:
                for pos, f in block.positions.items():
                    if f is device:
                        return f"{block.id}:{pos}"
        elif isinstance(device, CircuitBreaker):
            for bank in self.cb_banks:
                for pos, cb in bank.positions.items():
                    if cb is device:
                        return f"{bank.id}:{pos}"
        return ""

    def block_label_for(self, device: Fuse | CircuitBreaker) -> str:
        """Return the containing block/bank label for a fuse/CB, or ``""``."""
        if isinstance(device, Fuse):
            for block in self.fuse_blocks:
                for f in block.positions.values():
                    if f is device:
                        return block.label
        elif isinstance(device, CircuitBreaker):
            for bank in self.cb_banks:
                for cb in bank.positions.values():
                    if cb is device:
                        return bank.label
        return ""

    def add(self, *items) -> "Harness":
        for item in items:
            if isinstance(item, Component):
                if _append_unique(self.components, item):
                    self._collect_shield_groups(item)
            elif isinstance(item, SpliceNode):
                _append_unique(self.splice_nodes, item)
            elif isinstance(item, Terminal):
                _append_unique(self.terminals, item)
            elif isinstance(item, ShieldGroup):
                _append_unique(self.shield_groups, item)
            elif isinstance(item, Shield):
                _append_unique(self.shield_groups, item.group)
            elif isinstance(item, Bundle):
                _append_unique(self.bundles, item)
            elif isinstance(item, CanBusLine):
                _append_unique(self.can_buses, item)
            elif isinstance(item, FuseBlock):
                _append_unique(self.fuse_blocks, item)
            elif isinstance(item, CircuitBreakerBank):
                _append_unique(self.cb_banks, item)
            elif isinstance(item, Disconnect):
                _append_unique(self.disconnects, item)
        return self

    def autodetect(self, namespace: dict) -> None:
        """Populate the harness from a spec-file namespace.

        Scans *namespace* for instances of all harness types, then follows wire
        connections to catch any endpoints not directly assigned to variables.
        Skips objects already added (safe to call after manual harness.add()).
        """
        seen: set[int] = {
            id(obj)
            for obj in (
                *self.components,
                *self.splice_nodes,
                *self.terminals,
                *self.shield_groups,
                *self.bundles,
                *self.can_buses,
                *self.fuse_blocks,
                *self.cb_banks,
                *self.disconnects,
            )
        }
        root_terminal_ids: set[int] = {id(t) for t in self.terminals}
        root_terminal_ids.update(id(val) for val in namespace.values() if isinstance(val, Terminal))

        def _register(obj) -> bool:
            if id(obj) in seen:
                return False
            seen.add(id(obj))
            self.add(obj)
            return True

        def _enqueue_component(comp: Component) -> None:
            frontier.extend(comp._direct_pins.values())
            for conn in comp._connectors.values():
                frontier.extend(p for p in vars(conn).values() if isinstance(p, Pin))

        # ── Step 1: namespace scan ──────────────────────────────────────────
        for val in namespace.values():
            if isinstance(val, (Component, SpliceNode, Terminal, ShieldGroup)):
                _register(val)
            elif isinstance(val, Shield):
                _register(val.group)
            elif isinstance(val, (Bundle, CanBusLine, FuseBlock, CircuitBreakerBank, Disconnect)):
                _register(val)

        # ── Step 2: connection traversal ────────────────────────────────────
        # Build frontier from all instance pins of known components/splices
        # and from class-level pins of Component subclasses in the namespace.
        frontier: list = []

        for comp in list(self.components):
            frontier.extend(comp._direct_pins.values())
            for conn in comp._connectors.values():
                frontier.extend(p for p in vars(conn).values() if isinstance(p, Pin))

        for splice in list(self.splice_nodes):
            frontier.append(splice)

        for terminal in list(self.terminals):
            if _traversable_terminal(terminal, root_terminal_ids):
                frontier.append(terminal)

        for val in namespace.values():
            if isinstance(val, type) and issubclass(val, Component) and val is not Component:
                for av in vars(val).values():
                    if isinstance(av, Pin):
                        frontier.append(av)
                    elif isinstance(av, type) and issubclass(av, Connector) and av is not Connector:
                        frontier.extend(pv for pv in vars(av).values() if isinstance(pv, Pin))

        visited: set[int] = set()
        while frontier:
            item = frontier.pop()
            if id(item) in visited:
                continue
            visited.add(id(item))

            # Discover both sides of a protective device without connecting their nets.
            if isinstance(item, SupplyTerminal):
                _register(item.device)
                frontier.append(item.device)
            elif isinstance(item, (Fuse, CircuitBreaker)) and item._supply is not None and item._supply._connections:
                _register(item.supply)
                frontier.append(item.supply)

            for seg in getattr(item, "_connections", []):
                for sg in segment_shield_groups(seg):
                    if id(sg) not in seen:
                        seen.add(id(sg))
                        self.shield_groups.append(sg)
                for ep in (seg.end_a, seg.end_b):
                    if id(ep) in seen:
                        if isinstance(ep, Terminal) and _traversable_terminal(ep, root_terminal_ids):
                            frontier.append(ep)
                        continue
                    is_new = _register(ep)
                    if isinstance(ep, Pin):
                        comp = ep._component
                        if comp is not None and _register(comp):
                            _enqueue_component(comp)
                    elif isinstance(ep, Component):
                        if is_new:
                            _enqueue_component(ep)
                    elif isinstance(ep, SpliceNode):
                        frontier.append(ep)
                    elif isinstance(ep, Terminal) and _traversable_terminal(ep, root_terminal_ids):
                        frontier.append(ep)

        # ── Step 3: freeze bundles ──────────────────────────────────────────
        for bundle in self.bundles:
            bundle.freeze()

    @property
    def cut_unit(self) -> str:
        return self.length_policy.unit or self.length_unit

    def format_length(self, length: float | None, *, unit: str | None = None) -> str:
        """Render a numeric length in this harness's display unit, or '—' for None."""
        if length is None:
            return "—"
        if float(length).is_integer():
            return f"{int(length)} {unit or self.length_unit}"
        return f"{length:g} {unit or self.length_unit}"

    def format_wire_length(self, seg: WireSegment) -> str:
        """Format the physical length(s) of this wire for inline display.

        Returns an empty string for wires that don't belong in the bundle
        (unresolved ends, self-loops/straps). For a CAN-bus pin the wire has
        one length per adjacent bus device; those are joined with ``/``. For a
        wire passing through a Disconnect, each side is shown separately.
        """
        for bus in self.can_buses:
            for ep in (seg.end_a, seg.end_b):
                if isinstance(ep, Pin) and bus.covers_pin(ep):
                    pairs = bus.stub_lengths_for(ep, self)
                    if not pairs:
                        return ""
                    if len(pairs) == 1:
                        return self.format_length(pairs[0][0])
                    return " / ".join(
                        f"{self.format_length(length)}→{_connector_short_label(n)}" for length, n in pairs
                    )

        if seg.disconnect_pin is not None:
            sides = self.resolved_sides(seg)
            if sides is None:
                return ""
            return " | ".join(self.format_length(s) for s in sides)

        length = self.resolved_length(seg)
        if length is None:
            return ""
        att_a = self._attachment_for(seg.end_a)
        att_b = self._attachment_for(seg.end_b)
        if att_a is not None and att_a is att_b:
            return ""  # strap / jumper: both ends on same attachment
        return self.format_length(length)

    def resolved_length(self, seg: WireSegment) -> float | None:
        """Return the physical length of a wire from bundle state, or None.

        For a CAN pin in a known CanBusLine, returns the stub length to the
        bus tap. For a segment passing through a Disconnect, returns the sum
        of both per-side lengths (use ``resolved_sides`` to get them
        separately). Otherwise returns leg_a + trunk_distance + leg_b when
        both endpoints resolve inside the same bundle; None otherwise.
        """
        for bus in self.can_buses:
            for ep in (seg.end_a, seg.end_b):
                if isinstance(ep, Pin) and bus.covers_pin(ep):
                    return bus.segment_length_for(ep, self)

        if seg.disconnect_pin is not None and seg.disconnect_pin._can_bus is None:
            sides = self.resolved_sides(seg)
            if sides is None:
                return None
            len_a, len_b = sides
            if len_a is None or len_b is None:
                return None
            return len_a + len_b

        return resolve_route(self, seg.end_a, seg.end_b).length

    def resolved_sides(self, seg: WireSegment) -> tuple[float | None, float | None] | None:
        """For a segment with a Disconnect, return (side_a, side_b) physical lengths.

        Each side is computed within the bundle that owns its component
        endpoint, using the disconnect's attachment in that bundle. Returns
        ``None`` if the segment has no disconnect; either tuple element may be
        ``None`` if that side cannot be resolved (e.g. the disconnect is not
        attached to that side's bundle).
        """
        dpin = seg.disconnect_pin
        if dpin is None or dpin._can_bus is not None:
            return None
        disc = dpin._disconnect

        if disc is None:
            return (None, None)
        return resolve_route(self, seg.end_a, disc).length, resolve_route(self, disc, seg.end_b).length

    def acknowledge_can_topology(self, connector: Connector, *, reason: str, bus: CanBusLine | None = None) -> None:
        """Acknowledge one omitted connector or one missing attachment on a specific CAN bus."""
        if not reason.strip():
            raise ValueError("CAN topology acknowledgment requires a reason")
        self._can_topology_acknowledgments[(id(connector), id(bus) if bus is not None else None)] = reason

    def validate_bundles(self) -> list[str]:
        """Return warnings about bundle routing and CAN coverage."""
        return [*self._bundle_warnings(self.segments()), *(d.message for d in _can_coverage_diagnostics(self))]

    def _bundle_warnings(self, segments: list[WireSegment] | tuple[WireSegment, ...]) -> list[str]:
        warnings: list[str] = []
        for bundle in self.bundles:
            for point in bundle.breakouts:
                if point.parent and point.length_from_parent is None:
                    warnings.append(f"Bundle {bundle.name!r}: unmeasured trunk {point.parent.id} to {point.id}")
                for att in point.attachments:
                    if att.leg_length is None:
                        warnings.append(
                            f"Bundle {bundle.name!r}: unmeasured leg to {describe_attachment_target(att.target)}"
                        )
        for seg in segments:
            bundle_a, att_a = self._bundle_attachment_for(seg.end_a)
            bundle_b, att_b = self._bundle_attachment_for(seg.end_b)
            can_a = any(isinstance(seg.end_a, Pin) and bus.covers_pin(seg.end_a) for bus in self.can_buses)
            can_b = any(isinstance(seg.end_b, Pin) and bus.covers_pin(seg.end_b) for bus in self.can_buses)
            if can_a or can_b:
                continue
            if att_a is None and att_b is None:
                continue  # both unattached — not a bundle concern
            if att_a is None or att_b is None:
                warnings.append(
                    f"wire {_describe_endpoint(seg.end_a)} ↔ {_describe_endpoint(seg.end_b)}: one end unattached"
                )
            if seg.disconnect_pin is not None:
                disc = seg.disconnect_pin._disconnect
                desc = _describe_endpoint(seg.end_a) + " ↔ " + _describe_endpoint(seg.end_b)
                for side, bundle in (("a", bundle_a), ("b", bundle_b)):
                    if bundle is None:
                        continue
                    if disc is not None and bundle.attachment_for(disc) is None:
                        warnings.append(
                            f"wire {desc}: disconnect {disc.id!r} not attached in "
                            f"bundle {bundle.name!r} (side-{side} cannot resolve length)"
                        )
                continue
            if att_a is None or att_b is None:
                continue
            if att_a.breakout.bundle is not att_b.breakout.bundle:
                warnings.append(
                    f"wire {_describe_endpoint(seg.end_a)} ↔ {_describe_endpoint(seg.end_b)}: "
                    f"endpoints on different bundles ({att_a.breakout.bundle.name!r} vs "
                    f"{att_b.breakout.bundle.name!r})"
                )
        return warnings

    def _attachment_for(self, endpoint: AttachmentEndpoint) -> Attachment | None:
        for bundle in self.bundles:
            att = bundle.attachment_for(endpoint)
            if att is not None:
                return att
        return None

    def _bundle_attachment_for(self, endpoint: AttachmentEndpoint) -> tuple[Bundle, Attachment] | tuple[None, None]:
        attachment = self._attachment_for(endpoint)
        return (attachment.breakout.bundle, attachment) if attachment is not None else (None, None)

    def _collect_shield_groups(self, comp: Component) -> None:
        existing_ids = {id(sg) for sg in self.shield_groups}

        def _add_sg(sg) -> None:
            if sg is not None and id(sg) not in existing_ids:
                existing_ids.add(id(sg))
                self.shield_groups.append(sg)

        def _add(pin: Pin) -> None:
            _add_sg(pin.shield_group)

        def _add_inst(pin: Pin) -> None:
            _add_sg(pin.shield_group)
            for seg in pin._connections:
                for sg in segment_shield_groups(seg):
                    _add_sg(sg)

        for conn in comp._connectors.values():
            for attr_name, pin in _iter_class_pins(type(conn), Connector):
                _add(pin)
                inst = getattr(conn, attr_name, None)
                if isinstance(inst, Pin):
                    _add_inst(inst)

        for attr_name, pin in _iter_class_pins(type(comp), Component):
            _add(pin)
            inst = getattr(comp, attr_name, None)
            if isinstance(inst, Pin):
                _add_inst(inst)

    def segments(self) -> list[WireSegment]:
        """Return all unique WireSegments.

        Instance-level connections override class-level ones for the same pin.
        This allows multi-instance components to define per-instance wiring while
        single-instance components can rely on the class-level spec.
        """
        segments, _ = self._resolve_wiring(tuple(self._pin_bindings()))
        return segments

    def _projected_wiring(
        self, pins: tuple[PinBinding, ...]
    ) -> tuple[list[WireSegment], tuple[WireSegment, ...], dict[int, list[WireSegment]]]:
        concrete_disconnects = {
            frozenset((id(a), id(b))) for disconnect in self.disconnects for _, a, b, _ in disconnect._pending
        }
        segments, ambiguous = self._class_wiring.expand(self._effective_segments(pins), pins, concrete_disconnects)
        projected: dict[int, list[WireSegment]] = defaultdict(list)
        for segment in segments:
            if segment._projected_from is not None:
                for key in {id(segment.end_a), id(segment.end_b)}:
                    projected[key].append(segment)
        return segments, ambiguous, projected

    def _resolve_wiring(self, pins: tuple[PinBinding, ...]) -> tuple[list[WireSegment], tuple[WireSegment, ...]]:
        segments, ambiguous, projected = self._projected_wiring(pins)
        active_ids = {id(segment) for segment in segments}
        for disc in self.disconnects:
            disc.resolve(self, _active_ids=active_ids, _projected=projected)
        return segments, ambiguous

    def resolve(self) -> ResolvedGraph:
        """Bind pending disconnects and index effective connections for read-only queries."""
        pins = tuple(self._pin_bindings())
        segments, ambiguous = self._resolve_wiring(pins)
        adjacency = defaultdict(list)
        instances = defaultdict(list)
        for segment in segments:
            for key in {id(segment.end_a), id(segment.end_b)}:
                adjacency[key].append(segment)
        for binding in pins:
            instances[id(binding.effective)].append(binding.pin)
        ambiguous_ids = {id(segment) for segment in ambiguous}
        resolved_pins = []
        for binding in pins:
            effective = binding.effective
            if binding.pin is not effective:
                connections = adjacency[id(binding.pin)]
                inherited = [
                    segment for segment in adjacency[id(binding.effective)] if id(segment) not in ambiguous_ids
                ]
                if connections and not inherited:
                    effective = binding.pin
                    instances[id(effective)].append(binding.pin)
                connections.extend(inherited)
            resolved_pins.append(binding._replace(effective=effective))
        # The two layout stubs are not separate wires. Only active cable groups
        # with an explicit return join the two pins in the electrical graph.
        returns = {}
        for segment in segments:
            sg = segment.shield_group
            if not sg or not sg.return_path or id(sg) in returns or id(segment) in ambiguous_ids:
                continue
            for pin in (sg.drain, sg.drain_remote):
                if len(instances[id(pin)]) != 1 or not any(
                    isinstance(s.end_b, ShieldDrainTerminal) and s.end_b.return_group is sg for s in adjacency[id(pin)]
                ):
                    raise ValueError("Shield return requires two active, unambiguous drain pins")
            drains = [p for d in self.disconnects for p in d._pins.values() if p._shield_group is sg]
            if len(drains) > 1:
                raise ValueError("A shield return cannot span multiple drain cavities")
            returns[id(sg)] = WireSegment(
                "",
                "shield",
                "",
                sg.drain,
                sg.drain_remote,
                shielded=True,
                shield_group=sg,
                conductor_id="Shield return",
                system=segment.system,
                disconnect_pin=next(iter(drains), None),
            )
        return ResolvedGraph(
            tuple(segments),
            tuple(resolved_pins),
            MappingProxyType({key: tuple(items) for key, items in adjacency.items()}),
            MappingProxyType({key: tuple(items) for key, items in instances.items()}),
            (*self.splice_nodes, *self.terminals),
            self.can_buses,
            ambiguous_segments=ambiguous,
            shield_returns=MappingProxyType(returns),
        )

    def _pin_bindings(self):
        for comp in self.components:
            owners = [(None, comp, Component), *((name, conn, Connector) for name, conn in comp._connectors.items())]
            for name, owner, base in owners:
                seen = set()
                for attr, class_pin in _iter_class_pins(type(owner), base):
                    pin = getattr(owner, attr, None)
                    if isinstance(pin, Pin) and id(pin) not in seen:
                        seen.add(id(pin))
                        yield PinBinding(comp, name, pin, pin if pin._connections else class_pin)

    def _effective_segments(self, bindings: Iterable[PinBinding] | None = None) -> list[WireSegment]:
        pins: list[Pin] = []
        overridden: set[int] = set()
        fallback: set[int] = set()
        for comp, name, pin, effective in self._pin_bindings() if bindings is None else bindings:
            if effective is pin:
                owner = comp if name is None else comp._connectors[name]
                overridden.add(id(getattr(type(owner), pin._attr_name)))
            else:
                fallback.add(id(effective))
            pins.append(effective)

        # Class wires are shared by all instances that still use the fallback.
        # Filter at collection so a splice or the opposite pin can't restore
        # a segment whose class endpoint has been overridden everywhere.
        inactive = overridden - fallback
        seen: set[int] = set()
        result: list[WireSegment] = []

        def _collect(pin_or_splice):
            for seg in pin_or_splice._connections:
                if id(seg) not in seen and id(seg.end_a) not in inactive and id(seg.end_b) not in inactive:
                    seen.add(id(seg))
                    result.append(seg)

        for endpoint in (*pins, *self.splice_nodes):
            _collect(endpoint)

        for terminal in self.terminals:
            if isinstance(terminal, (Fuse, CircuitBreaker)) and terminal._supply is not None:
                _collect(terminal.supply)
            for seg in terminal._connections:
                if isinstance(seg.end_a, Terminal) and isinstance(seg.end_b, Terminal):
                    if id(seg) not in seen:
                        seen.add(id(seg))
                        result.append(seg)

        return result


def _connector_short_label(conn: Connector) -> str:
    comp = getattr(conn, "_component", None)
    if isinstance(comp, Component):
        return comp.label
    return type(conn).__name__


def _describe_endpoint(ep) -> str:
    return endpoint_description(ep)
