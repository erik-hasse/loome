from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from ..harness import Harness
from ..model import Pin, WireEndpoint, WireSegment

_active_keys: ContextVar[dict[str, str] | None] = ContextVar("builder_keys", default=None)


@contextmanager
def builder_context(harness, enabled):
    assignment = getattr(harness, "_wire_id_assignment", None)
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
    plan = assignment.plan
    labels = plan.labels_for_segment(seg)
    if not labels:
        return None
    if len(labels) == 1:
        return labels[0]
    at_a = local_pin is seg.end_a or any(pin is local_pin for pin in plan.graph.instances_for(seg.end_a))
    return labels[0] if at_a else labels[1]


def run_key_for_segment(harness, seg: WireSegment, local_pin: WireEndpoint | None = None) -> str | None:
    keys = _active_keys.get()
    if not keys:
        return None
    can_id = _can_pair_id_for(local_pin, harness) if isinstance(local_pin, Pin) else None
    if can_id:
        side = _can_disconnect_side(local_pin)
        return keys.get(can_id + (side or "").upper())
    label = physical_label(harness, seg, local_pin)
    return keys.get(label) if label else None


def builder_entries_for_script(harness) -> list[dict]:
    assignment = getattr(harness, "_wire_id_assignment", None)
    if assignment is None:
        return []
    plan = assignment.plan
    by_id = {entry.id: entry for entry in assignment.entries}
    entries = []
    for label, run in plan.runs():
        identity = plan.identities[label]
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
                "unit": harness.length_unit,
            }
        )
    return entries


def _can_disconnect_side(local_pin: Pin | None) -> str | None:
    if local_pin is None or not local_pin.disconnect_pins:
        return None
    if not any(pin._can_bus is not None for pin in local_pin.disconnect_pins):
        return None
    signal = (local_pin.signal_name or "").lower()
    if "low" in signal:
        return "a"
    if "high" in signal:
        return "b"
    return None


def _can_pair_id_for(pin: "Pin | None", harness: Harness) -> str | None:
    """Return the per-pair CAN cable wire-id for *pin*'s row, or None."""
    if pin is None or pin.shield_group is None or not pin.shield_group.single_oval:
        return None
    pair_ids = getattr(harness, "_can_pair_ids", None)
    if not pair_ids:
        return None
    info = _can_neighbor_info(pin, harness)
    if info is None:
        return None
    bus, neighbor = info
    if neighbor is None:
        return None
    dev = bus.connector_for_pin(pin)
    if dev is None:
        return None
    is_high = "high" in (pin.signal_name or "").lower()
    # H pin → previous neighbor, L pin → next neighbor.
    if is_high:
        return pair_ids.get((id(bus), id(neighbor), id(dev)))
    return pair_ids.get((id(bus), id(dev), id(neighbor)))


def _can_neighbor_info(pin: Pin, harness: Harness):
    """Return (bus, neighbor_connector | None) for a CAN pin, or None if not CAN."""
    if pin is None or pin.shield_group is None or not pin.shield_group.single_oval:
        return None
    for bus in harness.can_buses:
        if not bus.covers_pin(pin):
            continue
        dev = bus.connector_for_pin(pin)
        if dev is None:
            return (bus, None)
        idx = bus.devices.index(dev)
        is_high = "high" in (pin.signal_name or "").lower()
        if is_high:
            neighbor = bus.devices[idx - 1] if idx > 0 else None
        else:
            neighbor = bus.devices[idx + 1] if idx + 1 < len(bus.devices) else None
        return (bus, neighbor)
    return None
