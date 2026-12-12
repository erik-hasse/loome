"""Per-pin termination reports for component and connector pins."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import TYPE_CHECKING, Literal

from ._internal.endpoints import endpoint_label, is_local_segment
from ._internal.shields import is_single_oval_pin
from .exports import _render_json
from .fabrication import CableRun, RunIdentity, _disconnect_pin_label, plan_fabrication

if TYPE_CHECKING:
    from .harness import Harness


_FIELDS = [
    "component",
    "connector",
    "pin",
    "signal",
    "status",
    "wire_id",
    "label",
    "base_id",
    "cable_id",
    "side",
    "destination",
    "disconnect",
    "disconnect_pin",
    "gauge",
    "color",
    "notes",
]


def render_terminations(harness: Harness, format: Literal["csv", "json"] = "csv") -> str:
    """Render one row per pin termination, including local and unused pins."""
    if format not in {"csv", "json"}:
        raise ValueError(f"Unknown terminations format {format!r}")
    rows = _termination_rows(harness)
    if format == "json":
        return _render_json(harness, terminations=list(rows))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _termination_rows(harness: Harness):
    plan = plan_fabrication(harness)
    runs = {plan.identities[label]: (label, run) for label, run in plan.runs()}

    def destination_label(endpoint) -> str:
        matches = plan.graph.instances_for(endpoint)
        return endpoint_label(matches[0] if len(matches) == 1 else endpoint)

    can_pairs = _can_pairs(harness, runs)
    for component, connector, pin, effective in plan.graph.pins:
        row = dict.fromkeys(_FIELDS)
        row.update(component=component.label, connector=connector, pin=pin.number, signal=pin.signal_name)
        segment_rows = []
        for segment in plan.graph.connections_for(effective):
            at_source = segment.end_a is effective
            remote = segment.end_b if at_source else segment.end_a
            data = dict(
                destination=destination_label(remote),
                gauge=segment.gauge,
                color=segment.effective_color,
                notes=segment.notes,
            )
            if is_single_oval_pin(pin):
                continue
            if is_local_segment(segment):
                segment_rows.append(dict(row, status="local", **data))
                continue
            labels = plan.labels_for_segment(segment)
            label = (labels[0] if at_source else labels[-1]) if labels else ""
            identity = plan.identities.get(label, RunIdentity(segment.wire_id))
            _, run = runs.get(identity, ("", None))
            disconnect_pin = segment.disconnect_pin
            disconnect = disconnect_pin._disconnect if disconnect_pin is not None else None
            if disconnect_pin is not None and identity.side:
                data["destination"] = _disconnect_pin_label(disconnect_pin)
            segment_rows.append(
                dict(
                    row,
                    status="connected",
                    disconnect=disconnect.id if disconnect is not None else None,
                    disconnect_pin=disconnect_pin.number if disconnect_pin is not None else None,
                    **_run_fields(identity, label, run),
                    **data,
                )
            )

        if is_single_oval_pin(pin):
            for identity, label, run, destination in can_pairs.get(id(pin._connector), []):
                segment_rows.append(
                    dict(
                        row,
                        status="connected",
                        destination=destination,
                        gauge=run.gauge,
                        color=run.color,
                        **_run_fields(identity, label, run),
                    )
                )
            if not segment_rows and plan.graph.connections_for(effective):
                segment = plan.graph.connections_for(effective)[0]
                remote = segment.end_b if segment.end_a is effective else segment.end_a
                segment_rows.append(dict(row, status="can_stub", destination=destination_label(remote)))
        yield from segment_rows or [dict(row, status="unconnected")]


def _run_fields(identity: RunIdentity, label: str, run) -> dict:
    cable = isinstance(run, CableRun)
    wire_id = label or identity.base_id or None
    return {
        "wire_id": wire_id,
        "label": "" if cable and not run.marked else wire_id,
        "base_id": identity.base_id or None,
        "cable_id": wire_id if cable else None,
        "side": identity.side or None,
    }


def _can_pairs(harness: Harness, runs: dict):
    by_connector = defaultdict(list)
    pair_ids = getattr(harness, "_can_pair_ids", {})
    for bus in harness.can_buses:
        for index, (first, second) in enumerate(zip(bus.devices, bus.devices[1:]), 1):
            base_id = pair_ids.get((id(bus), id(first), id(second))) or f"{bus.name}-{index}"
            for connector, split_suffix, remote_side in ((first, "-a", "to_label"), (second, "-b", "from_label")):
                identity = RunIdentity(base_id, split_suffix)
                if identity not in runs:
                    identity = RunIdentity(base_id)
                record = runs.get(identity)
                if record is not None:
                    label, run = record
                    by_connector[id(connector)].append((identity, label, run, getattr(run, remote_side)))
    return by_connector
