import json

import pytest

from loome import (
    Bundle,
    Component,
    Connector,
    Disconnect,
    Fuse,
    GroundSymbol,
    Harness,
    Pin,
    Shield,
    SpliceNode,
    assign_wire_ids,
    validate,
)
from loome.bom import build_bom
from loome.exports import render_netlist
from loome.layout.bundle_layout import layout_bundle
from loome.layout.engine import layout
from loome.renderers.builder import builder_entries_for_script
from loome.renderers.svg import render
from loome.terminations import render_terminations


def test_shared_class_runs_match_builder_netlist_labels_and_terminations(tmp_path):
    class Device(Component):
        class J(Connector):
            feed = Pin(1)
            linked = Pin(2)

    fuse = Fuse("F")
    Device.J.feed >> Device.J.linked
    Device.J.feed >> fuse
    a, b = Device("A"), Device("B")
    harness = Harness("Parallel loads")
    harness.autodetect(locals())
    path = tmp_path / "spec.py"
    assign_wire_ids(harness, path)
    assign_wire_ids(harness, path, check=True, persist=False)
    wires = build_bom(harness).wires
    assert len(wires) == 2
    ids = {w.wire_id for w in wires}
    assert len(ids) == 2
    entries = builder_entries_for_script(harness)
    assert {e["label"] for e in entries} == ids
    netlist = json.loads(render_netlist(harness))
    assert {row["wire_id"] for row in netlist["segments"] if row["runs"]} == ids
    rows = json.loads(render_terminations(harness, "json"))["terminations"]
    assert {row["wire_id"] for row in rows if row["status"] == "connected"} == ids
    assert len([row for row in rows if row["status"] == "local"]) == 4
    svg = tmp_path / "output.svg"
    render(harness, layout(harness), svg, builder=True)
    markup = svg.read_text()
    for entry in entries:
        assert entry["label"] in markup
        assert entry["run_key"] in markup


def test_inactive_feed_cannot_color_active_wiring(tmp_path):
    class Unit(Component):
        power = Pin(1)
        other = Pin(2)

    fuse = Fuse("Old")
    splice = SpliceNode("Shared")
    Unit.power >> fuse
    Unit.power >> splice
    unit = Unit("Unit")
    unit.power >> GroundSymbol("GND")
    signal = unit.other.connect(splice)
    harness = Harness("Override")
    harness.autodetect(locals())
    assign_wire_ids(harness, None)
    assert harness.resolve().color_for(signal) == "W"
    assert signal.wire_id.startswith("GEN22W")
    assert next(w for w in build_bom(harness).wires if w.wire_id == signal.wire_id).color == "W"
    rows = json.loads(render_netlist(harness))["segments"]
    assert next(row for row in rows if row["wire_id"] == signal.wire_id)["color"] == "W"
    output = tmp_path / "wiring.svg"
    render(harness, layout(harness), output)
    assert "#dc2626" not in output.read_text()


def test_ambiguous_class_wiring_never_reaches_registry_or_bom(tmp_path):
    class Unit(Component):
        pin = Pin(1)

    class Remote(Component):
        pin = Pin(1)

    Unit.pin >> Remote.pin
    a, b, remote = Unit("A"), Unit("B"), Remote()
    h = Harness("Ambiguous")
    h.autodetect(locals())
    assert [issue.code for issue in validate(h)] == ["ambiguous-class-wiring"]
    with pytest.raises(ValueError, match="per-instance"):
        assign_wire_ids(h, tmp_path / "spec.py")
    assert not (tmp_path / "spec.wires.yaml").exists()
    with pytest.raises(ValueError, match="per-instance"):
        build_bom(h)


def test_reused_connector_type_keeps_each_slot_identity(tmp_path):
    class Jack(Connector):
        signal = Pin(1)

    class Device(Component):
        first = Jack
        second = Jack

    device = Device("Unit")
    common = SpliceNode("Common")
    Jack.signal >> common
    harness = Harness("Repeated slots")
    harness.autodetect(locals())
    assignment = assign_wire_ids(harness, None)
    assert len(assignment.entries) == 2
    paths = {row["path"] for row in json.loads(render_netlist(harness))["pins"]}
    assert paths == {"Unit[first.1]", "Unit[second.1]"}
    svg = tmp_path / "output.svg"
    render(harness, layout(harness), svg)
    assert 'id="pr-Unit-first-1"' in svg.read_text()
    assert 'id="pr-Unit-second-1"' in svg.read_text()


def test_bundle_rows_use_routed_sides_and_respect_unmarked_cable(tmp_path):
    class Base(Connector):
        signal = Pin(1)
        temp = Pin(2)

    class Unit(Component):
        class J(Base):
            pass

    a, b = Unit("A"), Unit("B")
    a.J.signal.connect(b.J.signal, wire_id="SIGNAL")
    with Shield(label="TRACK", marked=False):
        a.J.temp >> b.J.temp
    mate = Disconnect("D")
    mate.between(a.J.signal, b.J.signal)
    bundle = Bundle("Trunk")
    root = bundle.breakout("A")
    middle = bundle.breakout("Mate", after=root, length=10)
    end = bundle.breakout("B", after=middle, length=20)
    root.attach(a.J, leg_length=1)
    middle.attach(mate, leg_length=0)
    end.attach(b.J, leg_length=2)
    h = Harness("Test")
    h.autodetect(locals())
    assign_wire_ids(h, tmp_path / "spec.py")
    boxes = layout_bundle(bundle, h).attachment_boxes
    actual = {box.header.split("  (leg")[0]: {(row.wire_label, row.length) for row in box.rows} for box in boxes}
    assert actual["A.J"] == {("SIGNALA", 11), ("unlabeled", 33)}
    assert actual["B.J"] == {("SIGNALB", 22), ("unlabeled", 33)}


def test_parallel_shield_members_require_distinct_identities():
    class Device(Component):
        pin = Pin(1)

    a, b = Device("A"), Device("B")
    with Shield():
        a.pin >> b.pin
        b.pin >> a.pin
    h = Harness("Parallel")
    h.autodetect(locals())
    with pytest.raises(ValueError, match="Duplicate wire fingerprint"):
        assign_wire_ids(h, None)


def test_concrete_disconnect_preserves_other_class_legs_on_same_pin():
    class Unit(Component):
        feed = Pin(1)
        jumper = Pin(2)

    unit = Unit("A")
    fuse = Fuse("F")
    Unit.feed >> Unit.jumper
    Unit.feed >> fuse
    mate = Disconnect("D")
    mate.between(unit.feed, fuse)
    harness = Harness("Mixed")
    harness.autodetect(locals())
    assign_wire_ids(harness, None)
    rows = json.loads(render_terminations(harness, "json"))["terminations"]
    assert {row["status"] for row in rows if row["pin"] == 1} == {"connected", "local"}
    assert len(layout(harness).pin_rows[id(unit.feed)].connections) == 2
