import csv
import io
import json
from math import sqrt

import pytest

from loome import (
    Bundle,
    BundleSizing,
    CanBus,
    CanBusLine,
    Component,
    Connector,
    Disconnect,
    Harness,
    Pin,
    Shield,
    assign_wire_ids,
    build_trunks,
    load_spec,
)
from loome.layout.bundle_layout import layout_bundle
from loome.renderers.bundle import render_bundle
from loome.trunks import render_trunks


class Device(Component):
    p = Pin(1)
    q = Pin(2)


def test_mixed_tree_reports_each_crossing_once_in_either_direction():
    a, b, c, d = (Device(name) for name in "ABCD")
    a.p.connect(b.p, wire_id="AB")
    c.p.connect(a.q, wire_id="CA")
    b.q.connect(c.q, wire_id="BC")
    d.p.connect(c.q, wire_id="DC")
    main = Bundle("Main")
    root = main.breakout("root")
    fork = main.breakout("fork", after=root, length=None, passthrough="Hole")
    left = main.breakout("left", after=fork, length=0)
    right = main.breakout("right", after=fork, length=3)
    main.breakout("empty", after=right, length=1)
    left.attach(a, 0)
    right.attach(b, 1)
    root.attach(c, None)
    h = Harness("Test", bundle_sizing=BundleSizing(diameters_mm={"AB": 2, "CA": 3}, packing_fraction=0.8))
    h.autodetect(locals())
    report = build_trunks(h)
    shared, lhs, rhs, empty = report.sections
    assert shared.wires == ("BC", "CA") and shared.length is None
    assert shared.passthrough == "Hole"
    assert shared.missing_diameters == ("BC",) and shared.estimated_diameter_mm is None
    assert lhs.wires == ("AB", "CA") and lhs.length == 0
    assert lhs.estimated_diameter_mm == pytest.approx(sqrt(13 / 0.8))
    assert rhs.wires == ("AB", "BC")
    assert empty.wires == empty.cables == () and empty.estimated_diameter_mm is None
    assert report.unrouted == ("DC",)
    assert "Incomplete counts" in render_trunks(h)
    csv_rows = list(csv.DictReader(io.StringIO(render_trunks(h, "csv"))))
    assert csv_rows[0]["length"] == "" and csv_rows[1]["length"] == "0"
    assert csv_rows[0]["unrouted_count"] == "1"
    assert csv_rows[-1]["wire_count"] == "0"


def test_two_bundles_with_identical_breakout_names_and_split_cable(tmp_path):
    a, b = Device("A"), Device("B")
    with Shield(label="TRACK", marked=False):
        a.p.connect(b.p)
        a.q.connect(b.q)
    disc = Disconnect("D")
    disc.between(a.p, b.p)
    disc.between(a.q, b.q)
    first, second = Bundle("First"), Bundle("Second")
    for bundle, device in ((first, a), (second, b)):
        root = bundle.breakout("root")
        tip = bundle.breakout("tip", after=root, length=10)
        root.attach(device, 1)
        tip.attach(disc, 2)
    h = Harness("Split", bundle_sizing=BundleSizing(diameters_mm={"TRACK": 4, "TRACKB": 5}, packing_fraction=0.6))
    h.autodetect(locals())
    left, right = build_trunks(h).sections
    assert left.cables == left.unmarked == ("TRACKA",)
    assert right.cables == right.unmarked == ("TRACKB",)
    assert [left.estimated_diameter_mm, right.estimated_diameter_mm] == [4, 5]
    assert "TRACKB (unmarked)" in render_trunks(h, details=True)
    sheet = layout_bundle(second, h, trunks=build_trunks(h))
    out = tmp_path / "test.svg"
    render_bundle(sheet, h, out)
    text = out.read_text()
    assert "TRACK" not in text and "unlabeled" in text and "5.00 mm" in text


def test_can_hops_and_same_breakout_are_not_counted_as_individual_stubs():
    class Node(Component):
        class J(Connector):
            can = CanBus(1, 2)

    a, b, c = (Node(n) for n in "ABC")
    bus = CanBusLine("Network", [a.J, b.J, c.J])
    tree = Bundle("Tree")
    root = tree.breakout("root")
    tip = tree.breakout("tip", after=root, length=None)
    root.attach(a.J, 0)
    tip.attach(b.J, 1)
    tip.attach(c.J, 2)
    h = Harness("CAN")
    h.autodetect(locals())
    report = build_trunks(h)
    (section,) = report.sections
    assert section.cables == ("CAN22SH01",) and section.wires == ()
    assert section.estimated_diameter_mm is None
    assert report.same_breakout == ("CAN22SH02",)
    assert not report.unrouted


def test_demo_json_and_drawing_keep_unmeasured_runs(repo_root, tmp_path):
    h = load_spec(repo_root / "examples/partial_routing.py")
    assignment = assign_wire_ids(h, None)
    data = json.loads(render_trunks(h, "json"))
    assert data["packing_fraction"] == 0.7
    assert data["sections"][0]["wire_count"] == 2
    assert data["sections"][0]["cables"] == ["DATAA"]
    assert data["sections"][1]["length"] is None
    assert data["same_breakout"] == ["DATAB", "FEEDB"]
    assert h._wire_id_assignment is assignment
    bundle = next(b for b in h.bundles if b.name == "Main")
    sheet = layout_bundle(bundle, h, trunks=build_trunks(h))
    svg = tmp_path / "main.svg"
    render_bundle(sheet, h, svg)
    text = svg.read_text()
    assert "Panel opening" in text and "unmeasured" in text
    assert text.count("SENSE") == 2
    assert "FEEDB" not in text and "DATAB" not in text


@pytest.mark.parametrize("fraction,diameter", [(0, 2), (1.1, 1), (0.8, 0), (1, float("inf")), (float("nan"), 1)])
def test_sizing_inputs_must_be_explicit_and_valid(fraction, diameter):
    with pytest.raises(ValueError):
        BundleSizing(diameters_mm={"W": diameter}, packing_fraction=fraction)


def test_ambiguous_section_and_invalid_passthrough():
    bundle = Bundle("Test")
    with pytest.raises(ValueError, match="passthrough"):
        bundle.breakout("root", passthrough="hole")
    root = bundle.breakout("root")
    bundle.breakout("root", after=root)
    h = Harness("Ambiguous")
    h.autodetect(locals())
    with pytest.raises(ValueError, match="Duplicate breakout"):
        build_trunks(h)


def test_unattached_side_does_not_borrow_a_disconnect_path():
    a, b = Device("A"), Device("B")
    a.p.connect(b.p, wire_id="FEED")
    joint = Disconnect("D")
    joint.between(a.p, b.p)
    main = Bundle("Main")
    root = main.breakout("root")
    tip = main.breakout("tip", after=root, length=1)
    root.attach(a, 1)
    tip.attach(joint, 0)
    h = Harness("Split")
    h.autodetect(locals())
    report = build_trunks(h)
    assert report.unrouted == ("FEEDB",)
    assert report.sections[0].wires == ("FEEDA",)
    assert "1 run without a path" in render_trunks(h)


def test_no_sections_explains_missing_paths():
    a, b = Device("A"), Device("B")
    a.p.connect(b.p, wire_id="FEED")
    h = Harness("No bundles")
    h.autodetect(locals())
    assert "No trunk sections" in render_trunks(h)
    assert json.loads(render_trunks(h, "json"))["unrouted"] == ["FEED"]
