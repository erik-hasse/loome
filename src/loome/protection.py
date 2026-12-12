"""Trace protected loads on the resolved wiring graph and collect fuse schedules."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

from ._internal.endpoints import pin_label as _pin_label
from ._internal.endpoints import pin_owner_label as _class_owner_label
from ._internal.endpoints import terminal_load_kind as _terminal_kind
from .model import BusBar, CircuitBreaker, Fuse, Pin, Terminal, WireEndpoint, WireSegment

if TYPE_CHECKING:
    from .harness import Harness, ResolvedGraph


LoadKind = Literal["pin", "busbar", "ground", "offpage", "terminal"]


# ── data ────────────────────────────────────────────────────────────────────


@dataclass
class LoadEndpoint:
    kind: LoadKind
    label: str


@dataclass
class FuseScheduleEntry:
    device: Fuse | CircuitBreaker
    location: str
    wire: WireSegment | None
    wire_length: float | None
    loads: list[LoadEndpoint] = field(default_factory=list)
    output_wires: tuple[WireSegment, ...] = ()
    supply_wires: tuple[WireSegment, ...] = ()


def _expand_pin_load(pin: Pin, graph: ResolvedGraph) -> list[LoadEndpoint]:
    if pin._component is not None:
        return [LoadEndpoint(kind="pin", label=_pin_label(pin))]
    matches = graph.instances_for(pin)
    if matches:
        return [LoadEndpoint(kind="pin", label=_pin_label(instance)) for instance in matches]
    # Fall back to the class-level description.
    conn_name = pin._connector_class._connector_name if pin._connector_class is not None else ""
    sig = pin.signal_name or f"pin {pin.number}"
    owner = _class_owner_label(pin)
    label = f"[class] {owner}.{conn_name}.{sig}" if conn_name else f"[class] {owner}.{sig}"
    return [LoadEndpoint(kind="pin", label=label)]


def protected_net(start: Fuse | CircuitBreaker, graph: ResolvedGraph) -> tuple[WireEndpoint, ...]:
    """Follow jumpers, splices and bus bars but stop at other terminal symbols."""
    boundaries = (
        ep
        for segment in graph.segments
        for ep in (segment.end_a, segment.end_b)
        if isinstance(ep, Terminal) and not isinstance(ep, BusBar) and ep is not start
    )
    return graph.net_members(start, stop_at=boundaries)


def trace_loads(
    start: Fuse | CircuitBreaker,
    harness: Harness,
    index: dict[int, list[WireSegment]] | None = None,
    *,
    graph: ResolvedGraph | None = None,
) -> tuple[WireSegment | None, list[LoadEndpoint]]:
    """Return a unique output wire when present, plus the reachable protected loads."""
    graph = graph or harness.resolve()
    if index is not None:
        selected = {id(segment) for items in index.values() for segment in items}
        graph = replace(
            graph,
            segments=tuple(seg for seg in graph.segments if id(seg) in selected),
            adjacency={key: tuple(items) for key, items in index.items()},
            can_buses=harness.can_buses,
        )
    wires = graph.connections_for(start)
    loads: list[LoadEndpoint] = []
    for other in protected_net(start, graph):
        if other is start:
            continue
        if isinstance(other, Pin):
            loads.extend(_expand_pin_load(other, graph))
        elif isinstance(other, Terminal):
            loads.append(LoadEndpoint(kind=_terminal_kind(other), label=other.display_name()))
    loads.sort(key=lambda item: (item.kind, item.label))
    return (wires[0] if len(wires) == 1 else None), loads


def build_fuse_schedule(harness: "Harness") -> list[FuseScheduleEntry]:
    graph = harness.resolve()
    entries: list[FuseScheduleEntry] = []
    for device in [*harness.fuses, *harness.circuit_breakers]:
        wire, loads = trace_loads(device, harness, graph=graph)
        length = harness.resolved_length(wire) if wire is not None else None
        entries.append(
            FuseScheduleEntry(
                device=device,
                location=harness.location_for(device),
                wire=wire,
                wire_length=length,
                loads=loads,
                output_wires=graph.connections_for(device),
                supply_wires=graph.connections_for(device._supply) if device._supply is not None else (),
            )
        )
    return entries
