import csv
import io
import json
from pathlib import Path

import pytest

from loome import CanBus, CanBusLine, Component, Connector, Disconnect, Harness, Pin, Shield
from loome.spec import load_spec
from loome.terminations import render_terminations
from loome.wire_ids import assign_wire_ids


def test_termination_report_includes_physical_sides_local_and_unused_pins():
    class Box(Component):
        ground = Pin("GND", "Ground")

        class J1(Connector):
            linked = Pin(1, "Linked")
            free = Pin(2, "Free")

    source, target = Box("Source"), Box("Target")
    source.J1.linked.connect(target.J1.linked, wire_id="LINK", gauge=20, notes="route left")
    source.ground.local_ground()
    disconnect = Disconnect("D1")
    disconnect.between(source.J1.linked, target.J1.linked, pins=[3])
    harness = Harness("Terminations", components=[source, target], disconnects=[disconnect])
    assign_wire_ids(harness, None)

    report = json.loads(render_terminations(harness, "json"))
    rows = {(row["component"], row["pin"]): row for row in report["terminations"]}
    a, b = rows["Source", 1], rows["Target", 1]
    assert (a["wire_id"], a["side"], a["destination"]) == ("LINKA", "A", "D1:3")
    assert (b["wire_id"], b["side"], b["destination"]) == ("LINKB", "B", "D1:3")
    assert (a["disconnect"], a["disconnect_pin"], a["gauge"], a["notes"]) == ("D1", 3, 20, "route left")
    assert rows["Source", "GND"]["status"] == "local"
    assert rows["Source", "GND"]["wire_id"] is None
    assert rows["Source", 2]["status"] == "unconnected"

    csv_rows = list(csv.DictReader(io.StringIO(render_terminations(harness))))
    assert [row["status"] for row in csv_rows] == [row["status"] for row in report["terminations"]]


def test_class_wiring_reports_active_instance_and_unmarked_cable():
    class Source(Component):
        signal = Pin(1, "Output")

    class Target(Component):
        signal = Pin(2, "Input")

    with Shield(label="CABLE", marked=False) as shield:
        Source.signal.connect(Target.signal)
    source, target = Source("Transmitter"), Target("Receiver")
    harness = Harness("Class wire", components=[source, target], shield_groups=[shield.group])
    assign_wire_ids(harness, None)

    a, b = json.loads(render_terminations(harness, "json"))["terminations"]
    assert (a["component"], a["destination"], a["wire_id"], a["label"]) == (
        "Transmitter",
        "Receiver.Input",
        "CABLE",
        "",
    )
    assert (b["component"], b["destination"], b["cable_id"], b["label"]) == (
        "Receiver",
        "Transmitter.Output",
        "CABLE",
        "",
    )


def test_can_terminations_follow_neighbors_and_show_orphan_stubs():
    class Node(Component):
        class J1(Connector):
            can = CanBus(1, 2)

        def can_terminate(self):
            self.J1.can.terminate()

    a, b, c, orphan = (Node(name) for name in ("A", "B", "C", "Orphan"))
    bus = CanBusLine("Main", [a.J1, b.J1, c.J1])
    harness = Harness("CAN", components=[a, b, c, orphan], can_buses=[bus])
    assign_wire_ids(harness, None)

    rows = json.loads(render_terminations(harness, "json"))["terminations"]
    mid_high_rows = [row for row in rows if row["component"] == "B" and row["pin"] == 1]
    assert [(row["destination"], row["cable_id"]) for row in mid_high_rows] == [
        ("A.J1", "CAN22SH01"),
        ("C.J1", "CAN22SH02"),
    ]
    assert {row["status"] for row in rows if row["component"] == "Orphan"} == {"can_stub"}


@pytest.mark.parametrize("example", ["n14ev_axis", "n14ev_g3x"])
def test_example_oat_terminations_use_unmarked_split_cable(example):
    root = Path(__file__).resolve().parents[1]
    spec = root / "examples" / example / "avionics_harness.py"
    harness = load_spec(spec)
    assign_wire_ids(harness, spec, persist=False)

    rows = json.loads(render_terminations(harness, "json"))["terminations"]
    oat = [row for row in rows if row["base_id"] == "AD22SH20"]

    assert {row["wire_id"] for row in oat} == {"AD22SH20A", "AD22SH20B"}
    assert {row["label"] for row in oat} == {""}
    assert all(row["destination"].startswith("Left Wing Root:") for row in oat)


@pytest.mark.parametrize("example", ["n14ev_axis", "n14ev_g3x"])
def test_wing_can_cavities_and_inferred_power_color(example):
    spec = Path(__file__).resolve().parents[1] / "examples" / example / "avionics_harness.py"
    harness = load_spec(spec)
    plan = assign_wire_ids(harness, spec, persist=False, check=True).plan
    rows = json.loads(render_terminations(harness, "json"))["terminations"]
    can = [r for r in rows if r["base_id"] == "CAN22SH02"]
    assert len(can) == 4
    assert {r["disconnect"] for r in can} == {"Right Wing Root B"}
    assert {(r["side"], r["signal"], r["disconnect_pin"]) for r in can} == {
        (side, rail, number) for side in "AB" for rail, number in (("CAN High", 6), ("CAN Low", 7))
    }
    power = next(d for d in plan.disconnects if d.id == "Right Wing Root A")
    pin = next(p for p in power.pins if p.pin == "3")
    assert (pin.wire_id, pin.color) == ("AP22R02", "R")
