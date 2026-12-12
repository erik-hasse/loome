"""Machine-readable harness and fabrication reports."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from dataclasses import asdict
from typing import TYPE_CHECKING, Literal

from ._internal.attachments import describe_attachment_target
from ._internal.endpoints import endpoint_label, endpoint_path, is_local_segment
from ._internal.shields import segment_touches_single_oval_shield
from ._internal.systems import resolve_system
from .fabrication import CableRun, FabricationPlan, plan_fabrication
from .model import CircuitBreaker, Fuse, Pin, SpliceNode, SupplyTerminal, Terminal

if TYPE_CHECKING:
    from .bom import Bom, FuseScheduleEntry
    from .harness import Harness


def _render_json(harness: Harness, **fields) -> str:
    result = {"version": 1, "harness": harness.name, "length_unit": harness.length_unit, **fields}
    return json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def render_bom_json(bom: Bom, harness: Harness) -> str:
    data = asdict(bom)
    data["connectors"] = [
        {"component": component, "connector": connector, "pins": pins} for component, connector, pins in bom.connectors
    ]
    return _render_json(harness, length_unit=harness.cut_unit, **data)


def render_fuses_json(schedule: list[FuseScheduleEntry], harness: Harness) -> str:
    entries = [
        {
            "id": entry.device.id,
            "kind": "circuit_breaker" if isinstance(entry.device, CircuitBreaker) else "fuse",
            "name": entry.device.name,
            "amps": entry.device.amps,
            "location": entry.location,
            "wire_id": (entry.wire.wire_id or None) if entry.wire is not None else None,
            "wire_length": entry.wire_length,
            "output_wire_ids": sorted(w.wire_id for w in entry.output_wires),
            "supply_wire_ids": sorted(w.wire_id for w in entry.supply_wires),
            "loads": [asdict(load) for load in entry.loads],
        }
        for entry in schedule
    ]
    return _render_json(harness, entries=entries)


def _cut_rows(plan: FabricationPlan, length_unit: str):
    for label, run in plan.runs():
        identity = plan.identities[label]
        cable = isinstance(run, CableRun)
        side = identity.side or None
        yield {
            "id": label,
            "label": label if not cable or run.marked else "",
            "kind": "cable" if cable else "wire",
            "base_id": identity.base_id,
            "side": side,
            "system": run.system,
            "gauge": run.gauge,
            "color": run.color,
            "length": run.length,
            "length_unit": length_unit,
            "from": run.from_label,
            "to": run.to_label,
            "cable_id": label if cable else None,
            "conductors": run.conductors if cable else 1,
            "has_drain": run.has_drain if cable else None,
        }


def render_cut_list(harness: Harness, format: Literal["csv", "json"] = "csv") -> str:
    runs = _cut_rows(plan_fabrication(harness), harness.cut_unit)
    if format == "json":
        return _render_json(harness, length_unit=harness.cut_unit, runs=list(runs))
    if format != "csv":
        raise ValueError(f"Unknown cut list format {format!r}")
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "id",
            "label",
            "kind",
            "base_id",
            "side",
            "system",
            "gauge",
            "color",
            "length",
            "length_unit",
            "from",
            "to",
            "cable_id",
            "conductors",
            "has_drain",
        ],
    )
    writer.writeheader()
    writer.writerows(runs)
    return buffer.getvalue()


def render_netlist(harness: Harness) -> str:
    plan = plan_fabrication(harness)
    segments = plan.graph.electrical_segments()
    graph: dict[str, list[dict]] = {
        section: [] for section in ("components", "connectors", "pins", "terminals", "splices", "disconnects")
    }
    keys: dict[int, str] = {}
    class_pins: dict[int, list[str]] = defaultdict(list)

    def add(section: str, item: object, **fields) -> str:
        key = f"{section}/{len(graph[section]) + 1}"
        keys[id(item)] = key
        graph[section].append({"key": key, **fields})
        return key

    def add_pin(pin: Pin, component: str | None = None, connector: str | None = None) -> str:
        return add(
            "pins",
            pin,
            path=endpoint_path(pin),
            label=endpoint_label(pin),
            number=pin.number,
            signal=pin.signal_name,
            component=component,
            connector=connector,
            instance_pins=class_pins.get(id(pin), []),
        )

    def endpoint_key(endpoint: Pin | Terminal | SpliceNode) -> str:
        existing = keys.get(id(endpoint))
        if existing is not None:
            return existing
        if isinstance(endpoint, Pin):
            return add_pin(endpoint)
        fields = {"id": endpoint.id, "label": endpoint_label(endpoint), "kind": type(endpoint).__name__}
        if isinstance(endpoint, (Fuse, CircuitBreaker)):
            fields.update(name=endpoint.name, amps=endpoint.amps)
        elif isinstance(endpoint, SupplyTerminal):
            fields.update(device=endpoint_key(endpoint.device), side="supply")
        return add("splices" if isinstance(endpoint, SpliceNode) else "terminals", endpoint, **fields)

    for component in harness.components:
        comp_key = add(
            "components",
            component,
            label=component.label,
            stable_id=component.stable_id,
            type=type(component).__name__,
            system=component._system,
        )
        for name, connector in component._connectors.items():
            add("connectors", connector, component=comp_key, name=name, type=type(connector).__name__)
    for component, name, pin, effective in plan.graph.pins:
        connector_key = keys[id(component._connectors[name])] if name is not None else None
        pin_key = add_pin(pin, keys[id(component)], connector_key)
        if effective is not pin:
            class_pins[id(effective)].append(pin_key)

    for endpoint in (*harness.terminals, *harness.splice_nodes):
        endpoint_key(endpoint)
    for disconnect, row in zip(harness.disconnects, plan.disconnects, strict=True):
        add("disconnects", disconnect, **asdict(row))

    segment_rows = []
    for idx, segment in enumerate(segments, 1):
        local = is_local_segment(segment)
        can_stub = segment_touches_single_oval_shield(segment)
        pin = segment.disconnect_pin
        segment_rows.append(
            {
                "key": f"segments/{idx}",
                "wire_id": segment.wire_id or None,
                "conductor_id": segment.conductor_id,
                "from": endpoint_key(segment.end_a),
                "to": endpoint_key(segment.end_b),
                "gauge": segment.gauge,
                "color": plan.graph.color_for(segment),
                "system": resolve_system(segment, harness.default_system),
                "notes": segment.notes,
                "length": harness.resolved_length(segment),
                "local": local,
                "can_stub": can_stub,
                "shielded": segment.shielded,
                "disconnect": keys.get(id(pin._disconnect)) if pin is not None else None,
                "disconnect_pin": str(pin.number) if pin is not None else None,
                "runs": [] if local or can_stub else plan.labels_for_segment(segment),
            }
        )

    bundles = [
        {
            "name": bundle.name,
            "breakouts": [
                {
                    "id": breakout.id,
                    "parent": breakout.parent.id if breakout.parent is not None else None,
                    "length_from_parent": breakout.length_from_parent,
                    "attachments": [
                        {
                            "target": keys.get(id(attachment.target)),
                            "label": describe_attachment_target(attachment.target),
                            "leg_length": attachment.leg_length,
                        }
                        for attachment in breakout.attachments
                    ],
                }
                for breakout in bundle.breakouts
            ],
        }
        for bundle in harness.bundles
    ]
    can_buses = [
        {
            "name": bus.name,
            "devices": [keys.get(id(device)) for device in bus.devices],
            "terminations": [keys.get(id(device)) for device in bus.terminations],
        }
        for bus in harness.can_buses
    ]
    return _render_json(
        harness,
        **graph,
        segments=segment_rows,
        bundles=bundles,
        can_buses=can_buses,
        runs=list(_cut_rows(plan, harness.cut_unit)),
    )
