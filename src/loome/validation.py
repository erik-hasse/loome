"""Structured diagnostics for a loaded wiring harness."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, get_args

from ._internal.endpoints import endpoint_description, segment_fingerprint
from ._internal.source import SourceLocation
from .bundles import resolve_route
from .buses import _can_pin_pairs
from .connectors import ConnectorFace
from .model import CircuitBreaker, Connector, Fuse, GroundSymbol, Pin, ShieldDrainTerminal, SupplyTerminal, WireColor
from .ports import RS232, Thermocouple
from .protection import protected_net

if TYPE_CHECKING:
    from .harness import Harness, ResolvedGraph


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    severity: Literal["error", "warning"] = "warning"
    source: SourceLocation | None = None


def validate(harness: Harness, *, include_acknowledged: bool = False) -> list[Diagnostic]:
    """Run semantic checks on the resolved harness."""
    graph = harness.resolve()
    return [
        *(Diagnostic("bundle-topology", message) for message in harness._bundle_warnings(graph.segments)),
        *(
            Diagnostic(
                "ambiguous-class-wiring",
                f"Ambiguous shared class wiring for {segment_fingerprint(segment)}. Define per-instance wiring.",
                "error",
                segment._source,
            )
            for segment in graph.ambiguous_segments
        ),
        *_identity_diagnostics(harness, graph),
        *_face_diagnostics(harness, graph),
        *_color_diagnostics(graph),
        *_protection_diagnostics(harness, graph),
        *_can_coverage_diagnostics(harness, include_acknowledged=include_acknowledged),
        *_can_integrity_diagnostics(harness, graph),
    ]


def _identity_diagnostics(harness: Harness, graph: ResolvedGraph) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    active_endpoints = {id(end) for seg in graph.segments for end in (seg.end_a, seg.end_b)}
    active_endpoints.update(
        id(drain) for group in harness.shield_groups for drain in (group.drain, group.drain_remote) if drain is not None
    )

    seen_labels: set[str] = set()
    for comp in harness.components:
        if comp.label in seen_labels:
            diagnostics.append(
                Diagnostic(
                    "duplicate-component-label", f"component label {comp.label!r} is used more than once", "error"
                )
            )
        seen_labels.add(comp.label)
        diagnostics.extend(_pin_diagnostics(comp, comp.label, active_endpoints))
        for name, connector in comp._connectors.items():
            diagnostics.extend(_pin_diagnostics(connector, f"{comp.label}.{name}", active_endpoints))

    scope_by_terminal = {
        id(terminal): block
        for block in (*harness.fuse_blocks, *harness.cb_banks)
        for terminal in block.positions.values()
    }
    terminals = {id(terminal): terminal for terminal in harness.terminals}
    for scope in scope_by_terminal.values():
        terminals.update((id(terminal), terminal) for terminal in scope.positions.values())

    seen_terminals: set[tuple[type, int, str]] = set()
    for terminal in terminals.values():
        if isinstance(terminal, (ShieldDrainTerminal, SupplyTerminal)) or (
            isinstance(terminal, GroundSymbol) and terminal.local
        ):
            continue
        scope = scope_by_terminal.get(id(terminal))
        key = (type(terminal), id(scope), terminal.id)
        location = f" in {scope.id!r}" if scope is not None else ""
        if key in seen_terminals:
            diagnostics.append(
                Diagnostic(
                    "duplicate-terminal-id",
                    f"{type(terminal).__name__} ID {terminal.id!r} is used more than once{location}",
                    "error",
                )
            )
        seen_terminals.add(key)
        if scope is None and id(terminal) not in active_endpoints:
            diagnostics.append(
                Diagnostic("disconnected-terminal", f"{type(terminal).__name__} {terminal.id!r} has no active wiring")
            )
    return diagnostics


def _pin_diagnostics(owner: object, label: str, active_endpoints: set[int]) -> list[Diagnostic]:
    by_number: dict[str, dict[int, Pin]] = defaultdict(dict)
    for name, pin in vars(owner).items():
        if not isinstance(pin, Pin):
            continue
        effective_pin = pin if pin._connections else getattr(type(owner), name, pin)
        if id(pin) in active_endpoints or id(effective_pin) in active_endpoints:
            by_number[str(pin.number)][id(pin)] = pin

    # Thermocouple leads use conductor colors as their pin labels. Multiple
    # RS232 ports can also name the same physical signal-ground cavity.
    shared_ground_ids: set[int] = set()
    lead_ids: set[int] = set()
    for cls in type(owner).__mro__:
        for name in vars(cls):
            port = getattr(type(owner), name, None)
            if isinstance(port, RS232):
                shared_ground_ids.add(id(getattr(owner, f"{name}_gnd", None)))
            elif isinstance(port, Thermocouple):
                lead_ids.update(id(getattr(owner, f"{name}_{attr}", None)) for attr in port._pin_attrs)

    diagnostics = []
    for number, all_pins in by_number.items():
        pins = {key: pin for key, pin in all_pins.items() if key not in lead_ids}
        if len(pins) < 2 or pins.keys() <= shared_ground_ids:
            continue
        signals = ", ".join(pin.signal_name for pin in pins.values())
        diagnostics.append(
            Diagnostic(
                "duplicate-pin-number", f"{label} pin {number} is assigned to multiple signals ({signals})", "error"
            )
        )
    return diagnostics


def _color_diagnostics(graph: ResolvedGraph) -> list[Diagnostic]:
    supported = get_args(WireColor)
    return [
        Diagnostic(
            "unsupported-wire-color",
            f"wire {endpoint_description(seg.end_a)} ↔ {endpoint_description(seg.end_b)}: "
            f"unsupported color {seg.color!r}",
            "error",
            seg._source,
        )
        for seg in graph.segments
        if seg.color not in supported
    ]


def _connector_label(connector: Connector) -> str:
    component = getattr(connector, "_component", None)
    if component is None:
        return type(connector).__name__
    return f"{component.label}.{connector._connector_name}"


def _can_coverage_diagnostics(harness: Harness, *, include_acknowledged: bool = False) -> list[Diagnostic]:
    diagnostics = []
    covered = set()
    acknowledged = harness._can_topology_acknowledgments
    for bus in harness.can_buses:
        split_hops = {
            pin._can_pair: disconnect
            for disconnect in harness.disconnects
            for pin in disconnect._pins.values()
            if pin._can_bus is bus
        }
        attached = {}
        for device in bus.devices:
            covered.add(id(device))
            attached[id(device)] = harness._attachment_for(device)
            reason = acknowledged.get((id(device), id(bus)))
            if attached[id(device)] is None and (not reason or include_acknowledged):
                diagnostics.append(
                    Diagnostic(
                        "can-unattached-device",
                        f"CAN bus {bus.name!r}: device {_connector_label(device)} not attached to any bundle"
                        + (f" (acknowledged: {reason})" if reason else ""),
                    )
                )

        for start, end in zip(bus.devices, bus.devices[1:]):
            if attached[id(start)] is None or attached[id(end)] is None:
                continue
            disconnect = split_hops.get((id(start), id(end)))
            if disconnect is None:
                resolved = bool(resolve_route(harness, start, end).breakouts)
            else:
                resolved = all(resolve_route(harness, device, disconnect).breakouts for device in (start, end))
            if not resolved:
                diagnostics.append(
                    Diagnostic(
                        "can-route-disconnected",
                        f"CAN bus {bus.name!r}: no bundle route between "
                        f"{_connector_label(start)} and {_connector_label(end)}",
                    )
                )

    for component in harness.components:
        for connector in component._connectors.values():
            reason = acknowledged.get((id(connector), None))
            if id(connector) in covered or (reason and not include_acknowledged):
                continue
            if _can_pin_pairs(connector):
                diagnostics.append(
                    Diagnostic(
                        "can-unlisted-connector",
                        f"CAN-capable connector {_connector_label(connector)} not listed in any CanBusLine"
                        + (f" (acknowledged: {reason})" if reason else ""),
                    )
                )
    return diagnostics


def _can_integrity_diagnostics(harness: Harness, graph: ResolvedGraph) -> list[Diagnostic]:
    diagnostics = []
    active_segments = {id(segment) for segment in graph.segments}
    connectors = {id(connector) for component in harness.components for connector in component._connectors.values()}
    memberships: dict[int, str] = {}
    for bus in harness.can_buses:
        devices = {id(device): device for device in bus.devices}
        if len(devices) < 2:
            diagnostics.append(
                Diagnostic("can-bus-size", f"CAN bus {bus.name!r} needs at least two distinct devices", "error")
            )

        if len(devices) < len(bus.devices):
            diagnostics.append(Diagnostic("can-duplicate-device", f"CAN bus {bus.name!r} repeats a device", "error"))

        terminations = 0
        for device_id, device in devices.items():
            label = _connector_label(device)
            if device_id in memberships:
                diagnostics.append(
                    Diagnostic(
                        "can-duplicate-device",
                        f"{label} belongs to CAN buses {memberships[device_id]!r} and {bus.name!r}",
                        "error",
                    )
                )
            memberships[device_id] = bus.name
            if len(_can_pin_pairs(device)) > 1:
                diagnostics.append(
                    Diagnostic(
                        "can-ambiguous-port", f"CAN bus {bus.name!r}: {label} has more than one CAN port", "error"
                    )
                )
                continue
            if device_id not in connectors or not _can_pin_pairs(device):
                diagnostics.append(
                    Diagnostic("can-invalid-device", f"CAN bus {bus.name!r}: invalid CAN connector {label}", "error")
                )
                continue

            count = bus.termination_count(device, active_segments)
            terminations += count
            at_end = device is bus.devices[0] or device is bus.devices[-1]
            if count != int(at_end):
                expected = "one termination" if at_end else "no termination"
                diagnostics.append(
                    Diagnostic(
                        "can-termination-position",
                        f"CAN bus {bus.name!r}: {label} has {count} terminations and needs {expected}",
                        "error",
                    )
                )

        if terminations != 2:
            diagnostics.append(
                Diagnostic(
                    "can-termination-count",
                    f"CAN bus {bus.name!r} has {terminations} terminations and needs two",
                    "error",
                )
            )
    return diagnostics


def _protection_diagnostics(harness: Harness, graph: ResolvedGraph) -> list[Diagnostic]:
    issues = []
    seen_pairs: set[frozenset[int]] = set()
    for device in (*harness.fuses, *harness.circuit_breakers):
        if device._supply is not None:
            inputs = graph.connections_for(device.supply)
            if len(inputs) > 1:
                issues.append(
                    Diagnostic(
                        "multiple-supply-wires",
                        f"{device.id} has {len(inputs)} supply wires",
                        "error",
                        inputs[1]._source,
                    )
                )
        for other in protected_net(device, graph):
            if isinstance(other, SupplyTerminal) and other.device is device:
                issues.append(
                    Diagnostic("protection-bypass", f"{device.id} output is connected to its supply", "error")
                )
            if not isinstance(other, (Fuse, CircuitBreaker)) or other is device:
                continue
            pair = frozenset((id(device), id(other)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            names = sorted((device.id, other.id))
            issues.append(
                Diagnostic(
                    "multiple-protected-feeds", f"{names[0]} and {names[1]} feed the same protected net", "error"
                )
            )
    return issues


def _face_diagnostics(harness: Harness, graph: ResolvedGraph) -> list[Diagnostic]:
    """Check optional housing definitions after automatic drain allocation."""
    diagnostics = []

    def check(name, face, declared, active, sides=None):
        slots = {str(c.number): c for c in face.cavities}
        for key in sorted(declared):
            problem = None
            if key not in slots:
                problem = "not present on face"
            elif key in active:
                if slots[key].reserved:
                    problem = "reserved cavity is wired"
                elif sides is not None and key not in sides:
                    problem = "select A or B in first_sides"
            if problem:
                diagnostics.append(Diagnostic("connector-face", f"{name} cavity {key}: {problem}", "error"))

    keys = set()
    for component in harness.components:
        for name, connector in component._connectors.items():
            if not isinstance(connector.face, ConnectorFace):
                continue
            keys.add(f"{component.label}.{name}")
            pins = [b for b in graph.pins if b.pin._connector is connector]
            check(
                f"{component.label}.{name}",
                connector.face,
                {str(b.pin.number) for b in pins},
                {str(b.pin.number) for b in pins if graph.connections_for(b.effective)},
            )
    for disc in harness.disconnects:
        if disc.mating and (disc.id in keys or sum(d.id == disc.id for d in harness.disconnects) > 1):
            diagnostics.append(Diagnostic("connector-face", f"Ambiguous connector name {disc.id!r}", "error"))
        if disc.mating is None:
            continue
        active = {str(k) for k, p in disc._pins.items() if p._segments or p._shield_group is not None}
        check(disc.id, disc.mating.first, set(map(str, disc._pins)), active, disc.mating.first_sides)
    return diagnostics
