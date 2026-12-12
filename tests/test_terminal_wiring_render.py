from __future__ import annotations

import xml.etree.ElementTree as ET

from loome import Bundle, BusBar, Component, Disconnect, Fuse, GroundSymbol, Harness, LengthPolicy, Pin, SpliceNode
from loome.layout.engine import layout
from loome.renderers.builder import builder_entries_for_script
from loome.renderers.svg import render
from loome.wire_ids import assign_wire_ids


class _Load(Component):
    power = Pin(1, "Power")


def _svg(path):
    return ET.parse(path).getroot()


def _text(svg):
    return [node.text for node in svg.findall(".//{*}text")]


def test_terminal_wiring_adds_unanchored_runs_to_whole_harness_only(tmp_path):
    bus = BusBar("bus", "Battery bus")
    fuse = Fuse("fuse", "Main fuse", 5)
    junction = SpliceNode("junction", "Feed junction")
    remote = SpliceNode("remote", "Remote junction")
    ground = GroundSymbol("gnd", "Ground block")
    local_ground = GroundSymbol("local", "Local ground", local=True)
    load = _Load("Visible load")
    incoming = bus.connect(fuse)
    visible = fuse.connect(junction)
    bridge = remote.connect(ground)
    extension = remote.connect(SpliceNode("unanchored", "Unanchored junction"))
    load.power >> junction
    bus >> local_ground
    bundle = Bundle("Routes")
    root = bundle.breakout("Root")
    root.attach(bus, 0)
    root.attach(fuse, 0)
    harness = Harness("Mixed harness")
    harness.autodetect(locals())
    assignment = assign_wire_ids(harness, None)
    result = layout(harness)

    path = tmp_path / "whole.svg"
    render(harness, result, path, builder=True)
    svg = _svg(path)
    labels = _text(svg)
    assert "Terminal wiring" in labels
    assert float(svg.attrib["height"]) > result.canvas_height
    assert {"Battery bus", "Main fuse 5A", "Remote junction", "Unanchored junction", "Ground block"} <= set(labels)
    assert "Local ground" not in labels

    for segment, length in [(incoming, "0 in"), (bridge, "—"), (extension, "—")]:
        (label,) = assignment.plan.labels_for_segment(segment)
        assert labels.count(f"{label} / {length}") == 1
        run_key = next(entry["run_key"] for entry in builder_entries_for_script(harness) if entry["label"] == label)
        assert len(svg.findall(f".//{{*}}g[@data-seg-id='{run_key}']")) == 1

    (visible_label,) = assignment.plan.labels_for_segment(visible)
    assert labels.count(visible_label) == 1

    render(harness, result, path, component=load)
    component_labels = _text(_svg(path))
    assert "Terminal wiring" not in component_labels
    assert visible_label in component_labels


def test_terminal_disconnect_draws_both_physical_runs(tmp_path):
    bus = BusBar("bus", "Battery bus")
    splice = SpliceNode("junction", "Junction")
    segment = bus.connect(splice)
    disconnect = Disconnect("DC1")
    disconnect.between(bus, splice, pins=[4])
    bundle = Bundle("Routes")
    root = bundle.breakout("Root")
    root.attach(bus, 10)
    root.attach(disconnect, 2)
    root.attach(splice, 15)
    harness = Harness("Terminal disconnect", length_policy=LengthPolicy(unit="mm", extra_per_end=2))
    harness.autodetect(locals())
    assignment = assign_wire_ids(harness, None)

    path = tmp_path / "terminal.svg"
    render(harness, layout(harness), path, builder=True)
    svg = _svg(path)
    labels = _text(svg)
    label_a, label_b = assignment.plan.labels_for_segment(segment)
    assert labels.count("DC1:4") == 2
    assert f"{label_a} / 12 in" in labels
    assert f"{label_b} / 17 in" in labels
    for entry in builder_entries_for_script(harness):
        assert len(svg.findall(f".//{{*}}g[@data-seg-id='{entry['run_key']}']")) == 1
