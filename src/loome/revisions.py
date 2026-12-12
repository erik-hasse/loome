"""Compare the active fabrication runs of two harness revisions."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import TYPE_CHECKING

from .exports import _cut_rows
from .fabrication import plan_fabrication
from .wire_ids import assign_wire_ids

if TYPE_CHECKING:
    from .harness import Harness


def _snapshot(harness: Harness) -> dict[str, dict]:
    assignment = getattr(harness, "_wire_id_assignment", None)
    if assignment is None:
        assignment = assign_wire_ids(harness, None)
    fingerprints = {entry.id: entry.fingerprint for entry in assignment.entries}

    plan = plan_fabrication(harness)
    known_ids = {*plan.identities, *fingerprints}
    pins_by_id: dict[str, list[dict[str, str]]] = defaultdict(list)
    for disconnect in plan.disconnects:
        for pin in disconnect.pins:
            wire_ids = [pin.wire_id] if pin.wire_id in known_ids else pin.wire_id.split(", ")
            for wire_id in wire_ids:
                if wire_id in known_ids:
                    pins_by_id[wire_id].append(
                        {
                            "disconnect": disconnect.id,
                            "pin": pin.pin,
                            "signal": pin.signal_name,
                        }
                    )

    runs = {}
    for run in _cut_rows(plan, harness.length_unit):
        run_id = run["id"]
        base_id = run["base_id"]
        pins = [*pins_by_id[base_id]]
        if run_id != base_id:
            pins.extend(pins_by_id[run_id])
        run["fingerprint"] = fingerprints.get(base_id)
        run["endpoints"] = sorted((run.pop("from"), run.pop("to")))
        run["disconnect_pins"] = sorted(pins, key=lambda pin: (pin["disconnect"], pin["pin"], pin["signal"]))
        runs[run_id] = run
    return runs


def render_diff(before: Harness, after: Harness) -> str:
    """Emit additions, removals, and per-field changes keyed by physical run ID."""
    old = _snapshot(before)
    new = _snapshot(after)
    changed = []
    for run_id in sorted(old.keys() & new.keys()):
        fields = {
            field: {"before": value, "after": new[run_id][field]}
            for field, value in old[run_id].items()
            if value != new[run_id][field]
        }
        if fields:
            changed.append({"id": run_id, "fields": fields})
    result = {
        "version": 1,
        "before": {"harness": before.name, "length_unit": before.length_unit},
        "after": {"harness": after.name, "length_unit": after.length_unit},
        "added": [new[run_id] for run_id in sorted(new.keys() - old.keys())],
        "removed": [old[run_id] for run_id in sorted(old.keys() - new.keys())],
        "changed": changed,
    }
    return json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
