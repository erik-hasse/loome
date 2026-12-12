from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from ..model import (
    BusBar,
    CircuitBreaker,
    Fuse,
    GroundSymbol,
    OffPageReference,
    Pin,
    ShieldDrainTerminal,
    SpliceNode,
    SupplyTerminal,
    Terminal,
    WireEndpoint,
    WireSegment,
)

if TYPE_CHECKING:
    from ..harness import Harness, ResolvedGraph


class ActiveWiring:
    """An indexed view of the exact segments and pin bindings selected for a drawing."""

    def __init__(self, graph: ResolvedGraph):
        self.graph = graph
        self._ids = frozenset(map(id, graph.segments))
        self.effective = {id(binding.pin): binding.effective for binding in graph.pins}

    def __contains__(self, key: int) -> bool:
        return key in self._ids


ActiveIds = ActiveWiring | set[int]


def effective_pin(class_pin: Pin, inst_pin: Pin | None, active_ids: ActiveIds | None) -> Pin:
    if inst_pin is not None and isinstance(active_ids, ActiveWiring):
        return active_ids.effective.get(id(inst_pin), class_pin)
    return inst_pin if inst_pin is not None and inst_pin._connections else class_pin


@runtime_checkable
class HasConnections(Protocol):
    """Endpoint-like object that owns wire segments."""

    _connections: list[WireSegment]


def pin_owner_label(pin: Pin) -> str:
    comp = pin._component
    if comp is not None:
        return comp.label
    if pin._component_class is not None:
        return pin._component_class.__name__
    return "?"


def pin_connector_name(pin: Pin) -> str:
    owner = pin._connector or pin._connector_class
    return owner._connector_name if owner is not None else ""


def pin_label(pin: Pin) -> str:
    owner = pin_owner_label(pin)
    conn = pin_connector_name(pin)
    sig = pin.signal_name or f"pin {pin.number}"
    return f"{owner}.{conn}.{sig}" if conn else f"{owner}.{sig}"


def endpoint_label(endpoint: object, harness: Harness | None = None) -> str:
    """Human label for BOM rows, schedules, and diagnostics."""

    if isinstance(endpoint, Pin):
        return pin_label(endpoint)
    if isinstance(endpoint, SpliceNode):
        return endpoint.label or endpoint.id
    if isinstance(endpoint, Terminal):
        name = endpoint.display_name()
        device = endpoint.device if isinstance(endpoint, SupplyTerminal) else endpoint
        if harness is not None and isinstance(device, (Fuse, CircuitBreaker)):
            if location := harness.location_for(device):
                return f"{name} [{location}]"
        return name
    return repr(endpoint)


def endpoint_path(endpoint: object) -> str:
    """Stable endpoint identity used in wire-ID sidecar fingerprints."""

    if isinstance(endpoint, Pin):
        owner = getattr(endpoint._component, "stable_id", None) or pin_owner_label(endpoint)
        conn = pin_connector_name(endpoint)
        if conn:
            return f"{owner}[{conn}.{endpoint.number}]"
        return f"{owner}[{endpoint.number}]"
    if isinstance(endpoint, SpliceNode):
        return f"Splice[{endpoint.label or endpoint.id}]"
    if isinstance(endpoint, GroundSymbol):
        return f"GroundSymbol[{endpoint.label or endpoint.id}]"
    if isinstance(endpoint, OffPageReference):
        return f"OffPage[{endpoint.label or endpoint.id}]"
    if isinstance(endpoint, Fuse):
        return f"Fuse[{endpoint.name or endpoint.id}]"
    if isinstance(endpoint, CircuitBreaker):
        return f"CircuitBreaker[{endpoint.name or endpoint.id}]"
    if isinstance(endpoint, BusBar):
        return f"BusBar[{endpoint.label or endpoint.id}]"
    if isinstance(endpoint, Terminal):
        return f"{type(endpoint).__name__}[{endpoint.id}]"
    return repr(endpoint)


def segment_fingerprint(seg: WireSegment, instance_pins: Mapping[int, Pin] | None = None) -> str:
    def path(endpoint: WireEndpoint) -> str:
        pin = instance_pins.get(id(endpoint)) if instance_pins is not None else None
        return endpoint_path(pin if pin is not None else endpoint)

    ends = sorted((path(seg.end_a), path(seg.end_b)))
    if seg.conductor_id is not None:
        return "conductor:" + json.dumps([*ends, seg.conductor_id], ensure_ascii=False)
    return " <-> ".join(ends)


def active_connections(endpoint: HasConnections, active_ids: ActiveIds | None = None) -> list[WireSegment]:
    """Return the endpoint's connections visible in the current harness."""
    if isinstance(active_ids, ActiveWiring):
        return [s for s in active_ids.graph.connections_for(endpoint) if s.end_a is endpoint or s.end_b is endpoint]
    if active_ids is None:
        return endpoint._connections
    return [seg for seg in endpoint._connections if id(seg) in active_ids]


def other_endpoint(seg: WireSegment, endpoint: object, *aliases: object) -> WireEndpoint:
    """Return the endpoint at the other side of *seg*.

    *aliases* lets callers pass both an instance pin and its class-level pin.
    The renderer often has both because class-level connections can be drawn
    on instance rows.
    """

    candidates = (endpoint, *aliases)
    if any(seg.end_a is candidate for candidate in candidates):
        return seg.end_b
    if any(seg.end_b is candidate for candidate in candidates):
        return seg.end_a
    raise ValueError(f"{endpoint_label(endpoint)} is not an endpoint of {segment_fingerprint(seg)}")


def terminal_load_kind(terminal: Terminal) -> str:
    if isinstance(terminal, BusBar):
        return "busbar"
    if isinstance(terminal, GroundSymbol):
        return "ground"
    if isinstance(terminal, OffPageReference):
        return "offpage"
    return "terminal"


def is_local_segment(seg: WireSegment) -> bool:
    """True for wires that stay inside one connector/component or are layout stubs."""

    a, b = seg.end_a, seg.end_b
    if isinstance(a, ShieldDrainTerminal) or isinstance(b, ShieldDrainTerminal):
        return True
    if isinstance(a, GroundSymbol) and a.local:
        return True
    if isinstance(b, GroundSymbol) and b.local:
        return True
    if isinstance(a, Pin) and isinstance(b, Pin):
        if a._component is None and b._component is None:
            if a._component_class is not None and a._component_class is b._component_class:
                return a._connector_class is b._connector_class
        ca, cb = a._connector, b._connector
        if ca is not None and ca is cb:
            return True
        if ca is None and cb is None and a._component is not None and a._component is b._component:
            return True
    return False


def component_key_for_pin(pin: Pin) -> int:
    return id(pin._component) if pin._component is not None else id(pin._component_class)


def connector_key_for_pin(pin: Pin) -> int:
    return id(pin._connector) if pin._connector is not None else id(pin._connector_class)


def endpoint_description(endpoint: object) -> str:
    """Compact diagnostic label for validation warnings."""

    if isinstance(endpoint, Pin):
        owner = pin_owner_label(endpoint)
        conn = pin_connector_name(endpoint)
        pin = endpoint.signal_name or str(endpoint.number)
        return f"{owner}{'.' + conn if conn else ''}.{pin}"
    if isinstance(endpoint, (Terminal, SpliceNode)):
        return endpoint.id
    return repr(endpoint)
