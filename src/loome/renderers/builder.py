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
        pinout = plan.disconnect_pins(current_label)
        returns = plan.return_endpoints.get(current_label)
        entries.append(
            {
                **({"disconnect_pins": pinout} if pinout and not legacy else {}),
                **({"shield_return": list(returns)} if returns and not legacy else {}),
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
    if assignment is None:
        return None
    if any(pin.get("half") for entry in entries for pin in entry.get("disconnect_pins", ())):
        # Legacy keys cannot verify which housing received a wire.
        return None
    # Older plans did not capture individual cable cavities. Recover other
    # runs but require reconfirmation of cable sides whose pinout is unknown.
    previous = [{k: v for k, v in entry.items() if k not in {"disconnect_pins", "shield_return"}} for entry in entries]
    positional = _builder_entries(harness, legacy=True) if assignment.plan._legacy_runs else previous
    if len({entry["label"] for entry in positional}) != len(positional):
        positional = previous
    if previous == entries and positional == previous:
        return None
    return {
        "plan": harness_builder_key(harness, assignment.entries, positional),
        "previous": harness_builder_key(harness, assignment.entries, previous),
        "keys": {old["run_key"]: current["run_key"] for old, current in zip(positional, entries, strict=True)},
        "review": [
            e["run_key"]
            for e in entries
            if (e.get("disconnect_pins") or e.get("shield_return")) and e["kind"] != "segment"
        ],
    }
