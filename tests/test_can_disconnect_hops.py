import json

import pytest

from loome import CanBus, CanBusLine, Component, Connector, Disconnect, Harness, assign_wire_ids
from loome.terminations import render_terminations


def _harness_with_shared_disconnect(max_pins):
    class Node(Component):
        class J1(Connector):
            can = CanBus(1, 2)

    a, b, c = (Node(label) for label in ("A", "B", "C"))
    bus = CanBusLine("Main", devices=[a.J1, b.J1, c.J1])
    disconnect = Disconnect("D", max_pins=max_pins)
    disconnect.between(b.J1.can, a.J1.can)
    disconnect.between(b.J1.can, c.J1.can)
    harness = Harness("Network")
    harness.autodetect(locals())
    return harness, disconnect, a, b, c


def test_shared_can_disconnect_reports_each_hop_and_its_own_drain():
    harness, disconnect, a, b, c = _harness_with_shared_disconnect(max_pins=6)

    for _ in range(2):
        plan = assign_wire_ids(harness, None).plan
        [record] = plan.disconnects
        assert [(row.pin, row.wire_id, row.from_label, row.to_label) for row in record.pins] == [
            ("1", "CAN22SH01", "A.J1", "B.J1"),
            ("2", "CAN22SH01", "A.J1", "B.J1"),
            ("3", "CAN22SH02", "B.J1", "C.J1"),
            ("4", "CAN22SH02", "B.J1", "C.J1"),
            ("5", "CAN22SH01", "A.J1", "B.J1"),
            ("6", "CAN22SH02", "B.J1", "C.J1"),
        ]
        assert [row.gauge for row in record.pins[-2:]] == ["drain", "drain"]
        assert [row.cable_id for row in plan.cables] == ["CAN22SH01A", "CAN22SH01B", "CAN22SH02A", "CAN22SH02B"]
        first_hop = [disconnect[1], disconnect[2], disconnect[5]]
        second_hop = [disconnect[3], disconnect[4], disconnect[6]]
        assert a.J1.can._low.disconnect_pins == b.J1.can._high.disconnect_pins == first_hop
        assert b.J1.can._low.disconnect_pins == c.J1.can._high.disconnect_pins == second_hop


def test_shared_can_disconnect_counts_both_drains_before_binding_rails():
    harness, disconnect, a, b, c = _harness_with_shared_disconnect(max_pins=5)

    for _ in range(2):
        with pytest.raises(ValueError, match="needs 6 pins but max_pins is 5"):
            harness.resolve()
        assert len(disconnect._pins) == 4
        assert all(pin._can_pair is None for pin in disconnect._pins.values())
        assert all(not pin.disconnect_pins for node in (a, b, c) for pin in node.J1.can._inner_pins())


def test_intermediate_can_terminations_select_the_correct_hop_and_rail():
    harness, *_ = _harness_with_shared_disconnect(max_pins=6)
    assign_wire_ids(harness, None)
    rows = json.loads(render_terminations(harness, "json"))["terminations"]
    assert len(rows) == 8
    assert {r["disconnect"] for r in rows} == {"D"}
    assert {(r["wire_id"], r["pin"], r["disconnect_pin"]) for r in rows if r["component"] == "B"} == {
        ("CAN22SH01B", 1, 1),
        ("CAN22SH01B", 2, 2),
        ("CAN22SH02A", 1, 3),
        ("CAN22SH02A", 2, 4),
    }
