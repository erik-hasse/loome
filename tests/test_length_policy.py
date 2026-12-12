import csv
import io
import json

import pytest

from loome import Bundle, Component, Disconnect, Harness, LengthPolicy, Pin, Shield, assign_wire_ids
from loome.bom import build_bom, render_bom_csv, render_bom_md
from loome.exports import render_bom_json, render_cut_list, render_netlist
from loome.renderers.builder import builder_entries_for_script


class Device(Component):
    signal = Pin(1)
    aux = Pin(2)


def test_cut_allowances_apply_once_per_physical_side_and_keep_route_units():
    a, b = Device("A"), Device("B")
    segment = a.signal.connect(b.signal, wire_id="MAIN")
    mate = Disconnect("D")
    mate.between(a.signal, b.signal)
    bundle = Bundle("Branch")
    root = bundle.breakout("Root")
    root.attach(a, 1)
    root.attach(mate, 1)
    root.attach(b, 3)
    h = Harness(
        "cut",
        length_unit="in",
        length_policy=LengthPolicy(unit="mm", slack_percent=10, extra_per_end=5, minimum=70, round_up=5),
    )
    h.autodetect(locals())
    assign_wire_ids(h, None)
    assert h.resolved_sides(segment) == (2, 4)
    assert h.format_wire_length(segment) == "2 in | 4 in"
    expected = {"MAINA": 70, "MAINB": 125}
    bom = build_bom(h)
    assert bom.system_totals["GEN"].total_length == 195
    assert "195 mm" in render_bom_md(bom, h) and "195 mm" in render_bom_csv(bom, h)
    assert json.loads(render_bom_json(bom, h))["length_unit"] == "mm"
    graph = json.loads(render_netlist(h))
    assert graph["length_unit"] == "in" and graph["segments"][0]["length"] == 6
    for runs in (
        graph["runs"],
        json.loads(render_cut_list(h, "json"))["runs"],
        list(csv.DictReader(io.StringIO(render_cut_list(h)))),
    ):
        assert {r["id"]: float(r["length"]) for r in runs} == expected
        assert all(r["length_unit"] == "mm" for r in runs)
    assert {e["label"]: e["length"] for e in builder_entries_for_script(h)} == expected


def test_shield_gets_one_allowance_and_unknown_stays_unknown():
    a, b, c = Device("A"), Device("B"), Device("C")
    with Shield():
        a.signal >> b.signal
        a.aux >> b.aux
    b.aux >> c.aux
    bundle = Bundle("Branch")
    root = bundle.breakout("Root")
    root.attach(a, 2)
    root.attach(b, 3)
    h = Harness("cut", length_policy=LengthPolicy(extra_per_end=1, minimum=4))
    h.autodetect(locals())
    plan = assign_wire_ids(h, None).plan
    assert [r.length for r in plan.cables] == [7]
    assert [r.length for r in plan.wires] == [None]


def test_rounding_ignores_float_addition_noise():
    assert LengthPolicy(round_up=0.1).cut_length(0.1 + 0.2, "in") == 0.3
    assert LengthPolicy().cut_length(0, "in") == 0
    assert LengthPolicy(unit="ft").cut_length(12, "in") == 1


@pytest.mark.parametrize(
    "args", [{"unit": "unknown"}, {"minimum": -1}, {"slack_percent": float("nan")}, {"round_up": float("inf")}]
)
def test_invalid_policies_fail_early(args):
    with pytest.raises(ValueError):
        LengthPolicy(**args)
