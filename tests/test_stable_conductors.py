import json

import pytest

from loome import (
    CanBus,
    CanBusLine,
    Component,
    Connector,
    DifferentialPair,
    Disconnect,
    DisconnectPin,
    Harness,
    Pin,
    Shield,
)
from loome.exports import render_netlist
from loome.wire_ids import assign_wire_ids


class Device(Component):
    class J1(Connector):
        signal = Pin(1)


def test_parallel_conductors_keep_ids_across_renames_reordering_and_reversal(tmp_path):
    def build(left_label, right_label, *, reverse=False):
        left = Device(left_label, stable_id="source")
        right = Device(right_label, stable_id="target")
        mate = Disconnect("D", max_pins=1)
        mate.between(left.J1.signal, right.J1.signal, conductor_id="backup")
        a, b = left.J1.signal, right.J1.signal
        if reverse:
            b.connect(a, conductor_id="backup")
            (b >> a).conductor_id("primary")
        else:
            (a >> b).conductor_id("primary")
            a.connect(b, conductor_id="backup")
        harness = Harness("Parallel")
        harness.autodetect({"left": left, "right": right, "mate": mate})
        return harness

    spec = tmp_path / "spec.py"
    before = build("Left", "Right")
    assign_wire_ids(before, spec)
    before_ids = {seg.conductor_id: seg.wire_id for seg in before.segments()}

    after = build("East", "West", reverse=True)
    assign_wire_ids(after, spec, persist=False)
    assert {seg.conductor_id: seg.wire_id for seg in after.segments()} == before_ids
    assert len(set(before_ids.values())) == 2

    netlist = json.loads(render_netlist(after))
    rows = {row["wire_id"]: row for row in netlist["segments"]}
    assert {row["conductor_id"]: key for key, row in rows.items()} == before_ids
    assert {component["stable_id"] for component in netlist["components"]} == {"source", "target"}
    assert rows[before_ids["backup"]]["disconnect_pin"] == "1"
    assert rows[before_ids["primary"]]["disconnect_pin"] is None
    assert {pin["path"] for pin in netlist["pins"]} == {"source[J1.1]", "target[J1.1]"}
    assert {component["label"] for component in netlist["components"]} == {"East", "West"}


def test_disconnect_requires_selector_for_lazy_parallel_wires():
    source, target = Device("Source"), Device("Target")
    mate = Disconnect("D")
    mate.between(source.J1.signal, target.J1.signal)
    first = source.J1.signal.connect(target.J1.signal, conductor_id="first")
    harness = Harness("Parallel")
    harness.autodetect({"source": source, "target": target, "mate": mate})
    harness.segments()
    assert first.disconnect_pin is mate[1]

    second = source.J1.signal.connect(target.J1.signal, conductor_id="second")
    with pytest.raises(ValueError, match="Multiple wire segments.*specify conductor_id"):
        harness.segments()
    assert second.disconnect_pin is None


def test_stable_identity_applies_to_unique_class_fallback(tmp_path):
    class Source(Component):
        output = Pin(1)

    class Target(Component):
        input = Pin(1)

    Source.output.connect(Target.input)
    harness = Harness("Fallback")
    source = Source("First name", stable_id="source")
    target = Target("Target")
    harness.autodetect({"source": source, "target": target})

    spec = tmp_path / "spec.py"
    assign_wire_ids(harness, spec)
    assert "Target[1] <-> source[1]" in spec.with_suffix(".wires.yaml").read_text()


def test_disconnect_capacity_checks_declarative_slots():
    class Mate(Disconnect):
        signal = DisconnectPin(1)
        ground = DisconnectPin("G")

    with pytest.raises(ValueError, match="needs 2 pins but max_pins is 1"):
        Mate("D", max_pins=1)


def test_disconnect_capacity_includes_lazy_standalone_shield_drain():
    source, target = Device("Source"), Device("Target")
    mate = Disconnect("D", max_pins=1)
    mate.between(source.J1.signal, target.J1.signal)
    with Shield():
        signal = source.J1.signal.connect(target.J1.signal)
    harness = Harness("Shield")
    harness.autodetect({"source": source, "target": target, "mate": mate})

    with pytest.raises(ValueError, match="needs 2 pins but max_pins is 1"):
        harness.segments()
    assert signal.disconnect_pin is None


def test_disconnect_capacity_counts_port_drain_without_partially_allocating():
    class Node(Component):
        pair = DifferentialPair(1, 2)

    source, target = Node("Source"), Node("Target")
    mate = Disconnect("D", max_pins=2)
    with pytest.raises(ValueError, match="needs 3 pins but max_pins is 2"):
        mate.between(source.pair, target.pair)
    assert not mate._pins


def test_disconnect_capacity_counts_can_drain():
    class Node(Component):
        class J1(Connector):
            can = CanBus(1, 2)

    source, target = Node("Source"), Node("Target")
    bus = CanBusLine("CAN", devices=[source.J1, target.J1])
    mate = Disconnect("D", max_pins=2)
    signal_pins = mate.between(source.J1.can, target.J1.can)
    harness = Harness("CAN")
    harness.autodetect({"source": source, "target": target, "bus": bus, "mate": mate})

    with pytest.raises(ValueError, match="needs 3 pins but max_pins is 2"):
        harness.segments()
    assert all(pin._segment is None for pin in signal_pins)
