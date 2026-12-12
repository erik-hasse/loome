import csv
import io
import json

import pytest

from loome import (
    Bundle,
    CanBus,
    CanBusLine,
    Component,
    Connector,
    Disconnect,
    Harness,
    LengthPolicy,
    Pin,
    Shield,
    assign_wire_ids,
    resolve_route,
    validate,
)
from loome.exports import render_cut_list
from loome.layout.bundle_layout import layout_bundle
from loome.renderers.bundle import render_bundle
from loome.routing import render_routes


class Box(Component):
    data = Pin(1)
    aux = Pin(2)


def test_partial_tree_only_requires_sections_on_traversed_path(tmp_path):
    a, b, c = Box("A"), Box("B"), Box("C")
    a.data.connect(b.data, wire_id="AB")
    a.aux.connect(c.aux, wire_id="AC")
    c.data.connect(b.aux, wire_id="CB")
    tree = Bundle("Main")
    root = tree.breakout("root")
    fork = tree.breakout("fork", after=root, length=None)
    left = tree.breakout("left", after=fork, length=3)
    right = tree.breakout("right", after=fork, length=4)
    left.attach(a, 0)
    right.attach(b, 1)
    root.attach(c, None)
    h = Harness("Branches", length_policy=LengthPolicy(unit="mm", extra_per_end=1))
    h.autodetect(locals())
    plan = assign_wire_ids(h, None).plan
    route = plan.routes["AB"]
    assert route.breakouts == ("left", "fork", "right")
    assert route.sections == (3, 4)
    assert route.length == 8
    assert tree.distance(root, left) is None
    assert tree.distance(fork, fork) == 0
    assert resolve_route(h, b, a).sections == (4, 3)
    assert plan.routes["AC"].status == "unmeasured"
    assert plan.routes["CB"].length is None
    assert len([d for d in validate(h) if "unmeasured" in d.message]) == 2
    result = json.loads(render_routes(h, "json", unresolved=True))
    assert result["summary"] == {"resolved": 1, "total": 3}
    assert {row["id"] for row in result["routes"]} == {"AC", "CB"}
    assert all(row["cut_length"] is None for row in result["routes"])
    text = render_routes(h)
    assert text.count("Measure between fork and root in bundle Main") == 1
    assert text.count("Measure from root to C in bundle Main") == 1
    assert text.count("2 runs · AC, CB") == 2
    assert "A run can need more than one step." in text
    assert "Measure Main trunk fork ↔ root" in result["routes"][0]["actions"]
    assert "Measure C leg in Main" in result["routes"][0]["actions"]
    trace = render_routes(h, run_id="AB")
    assert "Routed length   8 in" in trace
    assert "Cut length      205.2 mm" in trace
    assert "Start leg" in trace and "0 in" in trace
    assert "Known lengths" not in trace
    assert "No unresolved runs" in render_routes(h, unresolved=True, run_id="AB")
    (row,) = csv.DictReader(io.StringIO(render_routes(h, "csv", run_id="AB")))
    assert float(row["routed_length"]) == 8 and row["length_unit"] == "in"
    assert float(row["cut_length"]) == 205.2 and row["cut_unit"] == "mm"
    assert row["from_leg"] == "0"
    path = tmp_path / "tree.svg"
    render_bundle(layout_bundle(tree, h), h, path)
    assert "—" in path.read_text()


def test_split_unmarked_cable_has_independent_routes_and_known_zero():
    a, b = Box("A"), Box("B")
    with Shield(label="PAIR", marked=False):
        a.data.connect(b.data)
        a.aux.connect(b.aux)
    mate = Disconnect("D")
    mate.between(a.data, b.data)
    mate.between(a.aux, b.aux)
    one, two = Bundle("One"), Bundle("Two")
    left, right = one.breakout("left"), two.breakout("right")
    left.attach(a, 0)
    left.attach(mate, 0)
    right.attach(mate, None)
    right.attach(b, 5)
    h = Harness("Split")
    h.autodetect(locals())
    result = json.loads(render_routes(h, "json"))
    assert result["summary"] == {"total": 2, "resolved": 1}
    first, second = result["routes"]
    assert first["routed_length"] == first["cut_length"] == 0
    assert second["from_bundle"] == "Two"
    assert second["actions"] == ["Measure D leg in Two"]
    assert second["cut_length"] is None
    assert first["label"] == second["label"] == ""
    assert "(unmarked)" in render_routes(h)


def test_missing_endpoint_and_separate_bundles():
    a, b, c = Box("A"), Box("B"), Box("C")
    a.data.connect(b.data, wire_id="AB")
    a.aux.connect(c.aux, wire_id="AC")
    first, second = Bundle("First"), Bundle("Second")
    first.breakout("start").attach(a, 1)
    second.breakout("end").attach(b, 2)
    h = Harness("Separate")
    h.autodetect(locals())
    plan = assign_wire_ids(h, None).plan
    assert plan.routes["AB"].status == "different_bundles"
    assert plan.routes["AC"].status == "missing_to"
    assert resolve_route(h, c, a).status == "missing_from"
    assert "Attach C" in render_routes(h, run_id="AC")


def test_can_hops_include_one_unmeasured_disconnect_side():
    class Node(Component):
        class J(Connector):
            can = CanBus(1, 2)

    a, b, c = (Node(label) for label in "ABC")
    bus = CanBusLine("Main", [a.J, b.J, c.J])
    mate = Disconnect("D")
    mate.between(a.J.can, b.J.can)
    one, two = Bundle("One"), Bundle("Two")
    start = one.breakout("start")
    start.attach(a.J, 2)
    start.attach(mate, 3)
    end = two.breakout("end")
    end.attach(mate, 1)
    fork = two.breakout("fork", after=end, length=None)
    fork.attach(b.J, 3)
    fork.attach(c.J, 4)
    h = Harness("Network")
    h.autodetect(locals())
    plan = assign_wire_ids(h, None).plan
    assert {label: r.length for label, r in plan.routes.items()} == {
        "CAN22SH01A": 5,
        "CAN22SH01B": None,
        "CAN22SH02": 7,
    }
    assert not any(d.code == "can-route-disconnected" for d in validate(h))
    cuts = json.loads(render_cut_list(h, "json"))["runs"]
    assert all(plan.routes[r["id"]].length == r["length"] for r in cuts)


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf")])
def test_invalid_dimensions_fail_even_on_an_incomplete_path(bad):
    bundle = Bundle("Main")
    root = bundle.breakout("root")
    with pytest.raises(ValueError, match="nonnegative"):
        root.attach(Box("A"), bad)
    with pytest.raises(ValueError, match="nonnegative"):
        bundle.breakout("branch", after=root, length=bad)
