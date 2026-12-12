from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from ..model import Pin, WireEndpoint, WireSegment
from ..wire_ids import harness_builder_key
from .can import can_row

_active_keys: ContextVar[dict[str, str] | None] = ContextVar("builder_keys", default=None)


@contextmanager
def builder_context(harness, enabled):
    assignment = harness._wire_id_assignment
    keys = None
    if enabled and assignment is not None:
        base = {entry.id: entry.run_key for entry in assignment.entries}
        keys = {
            label: base[identity.base_id] + identity.suffix for label, identity in assignment.plan.identities.items()
        }
    token = _active_keys.set(keys)
    try:
        yield
    finally:
        _active_keys.reset(token)


def physical_label(harness, seg, local_pin):
    assignment = harness._wire_id_assignment
    if assignment is None:
        return None
    return assignment.plan.run_id_at(seg, local_pin)


def run_key_for_segment(harness, seg: WireSegment, local_pin: WireEndpoint | None = None) -> str | None:
    keys = _active_keys.get()
    if not keys:
        return None
    row = can_row(local_pin, harness) if isinstance(local_pin, Pin) else None
    if row and row.cable_id:
        return keys.get(row.cable_id + row.side)
    label = physical_label(harness, seg, local_pin)
    return keys.get(label) if label else None


def _builder_entries(harness, *, legacy: bool = False) -> list[dict]:
    assignment = harness._wire_id_assignment
    if assignment is None:
        return []
    plan = assignment.plan
    by_id = {entry.id: entry for entry in assignment.entries}
    entries = []
    for current_label, current_run in plan.runs():
        label, run = current_label, current_run
        identity = plan.identities[label]
        if legacy and label in plan._legacy_runs:
            run, identity = plan._legacy_runs[label]
            label = run.cable_id
        entry = by_id[identity.base_id]
        entries.append(
            {
                "run_key": entry.run_key + identity.suffix,
                "id": entry.id,
                "label": label,
                "marked": getattr(run, "marked", True),
                "side": identity.side,
                "endpoints": [run.from_label, run.to_label],
                "fingerprint": entry.fingerprint,
                "system": entry.system,
                "kind": entry.kind,
                "gauge": run.gauge,
                "color": run.color,
                "length": run.length,
                "unit": harness.cut_unit,
            }
        )
    return entries


def builder_entries_for_script(harness) -> list[dict]:
    return _builder_entries(harness)


def builder_legacy_progress(harness, entries: list[dict]) -> dict | None:
    assignment = harness._wire_id_assignment
    if assignment is None or not assignment.plan._legacy_runs:
        return None
    legacy = _builder_entries(harness, legacy=True)
    if len({entry["label"] for entry in legacy}) != len(legacy):
        # The legacy planner rejected duplicate physical labels.
        return None
    return {
        "plan": harness_builder_key(harness, assignment.entries, legacy),
        "keys": {previous["run_key"]: current["run_key"] for previous, current in zip(legacy, entries, strict=True)},
    }
