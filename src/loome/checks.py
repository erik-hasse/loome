"""Bench records for physical conductors and isolation candidates on distinct modeled nets."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import asdict, dataclass, fields
from itertools import combinations
from typing import TYPE_CHECKING

from ._internal.endpoints import endpoint_label, pin_connector_name, pin_owner_label
from .exports import _render_json
from .model import GroundSymbol, OffPageReference, Pin, SpliceNode, Terminal

if TYPE_CHECKING:
    from .workshop import WorkSelection


@dataclass(frozen=True)
class Check:
    kind: str
    runs: tuple[str, ...]
    start: str
    end: str
    signal: str
    result: str = ""
    measurement: str = ""
    notes: str = ""


def _pin_name(pin, harness=None):
    if isinstance(pin, (Terminal, SpliceNode)):
        name = endpoint_label(pin, harness)
        return name if name == pin.id else f"{name} ({pin.id})"
    return ".".join(filter(None, (pin_owner_label(pin), pin_connector_name(pin)))) + f" · pin {pin.number}"


def _cavity(binding, side):
    half = binding.half or f"run side {side}"
    return f"{binding.disconnect} · {half} · cavity {binding.pin}"


def build_checks(work: WorkSelection, *, isolation: bool = True) -> list[Check]:
    plan = work.plan
    graph = plan.graph
    conductors = defaultdict(list)
    ports = defaultdict(dict)
    net_ids = {}

    def pin_for(endpoint):
        pins = graph.instances_for(endpoint)
        return pins[0] if len(pins) == 1 else endpoint

    def register(endpoint, label):
        if not isolation or not isinstance(endpoint, Pin):
            return
        owner = endpoint._connector or endpoint._component
        if owner is None:
            return
        key = id(owner)
        name = _pin_name(endpoint)
        if id(endpoint) not in net_ids:
            for member in graph.net_members(endpoint):
                net_ids[id(member)] = id(endpoint)
        net = net_ids.get(id(endpoint))
        if net is None:
            return
        if name not in ports[key]:
            ports[key][name] = (net, set())
        ports[key][name][1].add(label)

    for seg in graph.electrical_segments():
        labels = plan.labels_for_segment(seg)
        a, b = pin_for(seg.end_a), pin_for(seg.end_b)
        for index, label in enumerate(labels):
            if label not in work.cuts:
                continue
            ends = (a, b) if len(labels) == 1 else (a,) if index == 0 else (b,)
            for endpoint in ends:
                register(endpoint, label)
            names = [_pin_name(e, work.harness) for e in ends]
            if len(labels) > 1:
                binding = next(
                    c
                    for c in plan.cavities[label]
                    if c.pin == seg.disconnect_pin.number and c.disconnect == seg.disconnect_pin._disconnect.id
                )
                names.append(_cavity(binding, plan.identities[label].side))
            signal = seg.conductor_id or next((e.signal_name for e in ends if isinstance(e, Pin) and e.signal_name), "")
            if any(isinstance(e, (OffPageReference, GroundSymbol)) for e in ends):
                conductors[label].append(Check("review", (label,), *names, f"{signal} · confirm physical endpoint"))
            else:
                conductors[label].append(Check("continuity", (label,), *names, signal))

    rails = defaultdict(list)
    for pin_binding in graph.pins:
        pin = pin_binding.pin
        for end in plan.can_ends.get(id(pin), ()):
            if end.label in work.cuts:
                register(pin, end.label)
                rails[end.label, end.rail].append(_pin_name(pin))
    for (label, rail), points in rails.items():
        points.extend(
            _cavity(c, plan.identities[label].side) for c in plan.cavities.get(label, ()) if c.conductor == rail
        )
        if len(points) == 2:
            conductors[label].append(Check("continuity", (label,), *points, f"CAN {rail}"))

    checks = []
    for label, row in work.cuts.items():
        items = conductors[label]
        has_return = label in plan.return_endpoints
        if len(items) != row["conductors"] + int(has_return):
            checks.append(Check("review", (label,), row["from"], row["to"], "Confirm conductor endpoints"))
        else:
            checks.extend(items)
        drains = [
            _cavity(c, plan.identities[label].side) for c in plan.cavities.get(label, ()) if c.conductor == "drain"
        ]
        if not has_return and (drains or row["has_drain"]):
            checks.append(
                Check(
                    "review",
                    (label,),
                    ", ".join(drains) or row["from"],
                    "Shield / drain",
                    "Confirm bonding and floating ends",
                )
            )
    if not isolation:
        return checks
    for pins in ports.values():
        for (a, (net_a, a_ids)), (b, (net_b, b_ids)) in combinations(sorted(pins.items()), 2):
            if net_a != net_b:
                checks.append(Check("isolation", tuple(sorted(a_ids | b_ids)), a, b, "Distinct modeled nets"))
    return checks


def render_checks(work: WorkSelection, format="csv", *, kind=None) -> str:
    items = [
        item for item in build_checks(work, isolation=kind in (None, "isolation")) if not kind or item.kind == kind
    ]
    if format == "json":
        return _render_json(work.harness, checks=[asdict(item) for item in items])
    if format != "csv":
        raise ValueError(f"Unknown checks format {format!r}")
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=[f.name for f in fields(Check)])
    writer.writeheader()
    for item in items:
        writer.writerow({**asdict(item), "runs": ", ".join(item.runs)})
    return out.getvalue()
