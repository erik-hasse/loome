import json

from loome import Component, Disconnect, Harness, Pin, Shield, assign_wire_ids
from loome.bom import build_bom
from loome.exports import render_cut_list
from loome.renderers.builder import builder_context, builder_entries_for_script, physical_label, run_key_for_segment
from loome.wire_ids import harness_builder_key


def _shared_shield(reverse=False):
    class Device(Component):
        signal = Pin(1)
        return_pin = Pin(2)

    first, second, hub = (Device(name) for name in ("A", "B", "Hub"))
    branches = (second, first) if reverse else (first, second)
    disconnect = Disconnect("D")
    segments = {}
    with Shield(label="DATA"):
        for device in branches:
            pairs = ((device.signal, hub.signal), (hub.return_pin, device.return_pin))
            for left, right in pairs:
                source, destination = (right, left) if reverse else (left, right)
                segment = source.connect(destination)
                # Keep physical slots fixed when reversing declaration order.
                cavity = source.number + (2 if device is second else 0)
                disconnect.between(source, destination, pins=[cavity])
                segments[(device.label, source.number)] = segment
    harness = Harness("Network")
    harness.autodetect(locals())
    return harness, segments, hub, first, second


def test_shared_shield_buckets_have_stable_physical_labels_and_builder_keys(tmp_path):
    path = tmp_path / "network.py"
    original, _, _, _, _ = _shared_shield()
    initial = assign_wire_ids(original, path)
    rebuilt, segments, hub, first, second = _shared_shield(reverse=True)
    assigned = assign_wire_ids(rebuilt, path, persist=False, check=True)
    assert assigned.entries == initial.entries
    assert [entry.id for entry in assigned.entries] == ["DATA"]

    entries = {entry["label"]: entry for entry in builder_entries_for_script(rebuilt)}
    before = {entry["label"]: entry for entry in builder_entries_for_script(original)}
    assert entries == before
    assert harness_builder_key(original, initial.entries, list(before.values())) == harness_builder_key(
        rebuilt, assigned.entries, list(entries.values())
    )
    bom = build_bom(rebuilt)
    cut_list = json.loads(render_cut_list(rebuilt, "json"))["runs"]
    labels = {"DATA@AA", "DATA@AB", "DATA@BA", "DATA@BB"}
    assert set(entries) == {row.cable_id for row in bom.shielded_cables} == {row["id"] for row in cut_list} == labels
    assert len({item["run_key"] for item in entries.values()}) == 4
    for branch in (first, second):
        with builder_context(rebuilt, enabled=True):
            for number, hub_pin, branch_pin in ((1, hub.signal, branch.signal), (2, hub.return_pin, branch.return_pin)):
                segment = segments[(branch.label, number)]
                assert physical_label(rebuilt, segment, hub_pin) == f"DATA@{branch.label}A"
                assert physical_label(rebuilt, segment, branch_pin) == f"DATA@{branch.label}B"
                assert run_key_for_segment(rebuilt, segment, hub_pin) == entries[f"DATA@{branch.label}A"]["run_key"]
                assert run_key_for_segment(rebuilt, segment, branch_pin) == entries[f"DATA@{branch.label}B"]["run_key"]


def test_two_buckets_with_same_end_label_are_distinguished():
    class Device(Component):
        signal = Pin(1)

    a, b, c = (Device(name) for name in ("A", "B", "C"))
    with Shield(label="DATA"):
        a.signal.connect(b.signal)
        a.signal.connect(c.signal)
        b.signal.connect(c.signal)
    harness = Harness("Network")
    harness.autodetect(locals())

    plan = assign_wire_ids(harness, None).plan
    labels = {cable.cable_id for cable in plan.cables}
    assert len(labels) == 3
    assert "DATA@B" in labels
    assert all(label.startswith("DATA@C-") for label in labels - {"DATA@B"})
