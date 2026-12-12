import json
from xml.etree import ElementTree as ET

import pytest

from loome import (
    CanBus,
    CanBusLine,
    Cavity,
    Component,
    Connector,
    ConnectorFace,
    Disconnect,
    Harness,
    MatingPair,
    Pin,
    Shield,
    assign_wire_ids,
    build_faces,
    load_spec,
    validate,
)
from loome.faces import render_faces_json
from loome.renderers.builder import builder_entries_for_script, builder_legacy_progress
from loome.renderers.faces import render_faces_svg
from loome.revisions import render_diff
from loome.wire_ids import harness_builder_key


def test_mirrored_key_up_views_and_mixed_run_sides(repo_root):
    h = load_spec(repo_root / "examples/connector_faces.py")
    assert not validate(h)
    first, second = build_faces(h, "D1")
    assert [(p.number, p.x, p.y) for p in second.positions] == [(p.number, 2 - p.x, p.y) for p in first.positions]
    assert [p.status for p in first.positions] == ["wired", "wired", "unused", "wired", "reserved"]
    assert [p.markings for p in first.positions] == [("OUTA",), ("RETURNB",), (), ("FEEDA",), ()]
    assert [p.markings for p in second.positions] == [("OUTB",), ("RETURNA",), (), ("FEEDB",), ()]
    assert first.positions[1].signal == "Data in"
    assert second.positions[1].signal == "Data out"
    assert first.positions[3].contact == "Large socket"
    assert second.positions[3].contact == "Pin"
    xml = ET.fromstring(render_faces_svg([first, second]))
    circles = xml.findall("{*}circle")
    assert len(circles) == 20
    # Cavity 1 moves from left to right in the rear view, mirroring the mate.
    for offset, reverse in ((0, False), (5, True), (10, True), (15, False)):
        xs = [float(c.get("cx")) for c in circles[offset : offset + 3]]
        assert xs == sorted(xs, reverse=reverse)
        assert float(circles[offset].get("cy")) < float(circles[offset + 3].get("cy"))
    for component, expected in (("Panel.J1", "RETURNB"), ("Remote.J1", "OUTB")):
        (sheet,) = build_faces(h, component)
        assert sheet.positions[1].markings == (expected,)


def _pair(sides):
    plug = ConnectorFace("Plug", (Cavity(1, 0, 0), Cavity(2, 1, 0), Cavity(3, 2, 0)), contact="Socket")
    return MatingPair(plug, plug.mate("Mate", contact="Pin"), sides)


def _shielded(sides):
    class Unit(Component):
        class J(Connector):
            face = ConnectorFace("Equipment", (Cavity(1, 0, 0), Cavity(2, 1, 0)))
            p = Pin(1, "A & B")
            q = Pin(2)

    a, b = Unit("A"), Unit("B")
    with Shield(marked=False, label="NEVER_PRINT"):
        a.J.p.connect(b.J.p)
        a.J.q.connect(b.J.q)
    d = Disconnect("D", mating=_pair(sides))
    d.between(a.J.p, b.J.p)
    d.between(a.J.q, b.J.q)
    h = Harness("Shielded")
    h.autodetect(locals())
    return h


def test_drain_mapping_and_unmarked_cable_never_leak_tracking_ids():
    h = _shielded({1: "A", 2: "A", 3: "A"})
    sheets = build_faces(h)
    assert len(sheets) == 4
    for sheet in sheets:
        assert all(not p.markings and p.notes == ("unmarked",) for p in sheet.positions)
    assert sheets[-1].positions[-1].signal == "Shield drain"
    svg = render_faces_svg(sheets)
    ET.fromstring(svg)
    assert "NEVER_PRINT" not in svg and "NEVER_PRINT" not in render_faces_json(h)
    assert "A &amp; B" in svg


def test_inconsistent_cable_halves_block_registry_write(tmp_path):
    h = _shielded({1: "A", 2: "B", 3: "A"})
    with pytest.raises(ValueError, match="splits a cable"):
        assign_wire_ids(h, tmp_path / "test.py")
    assert not (tmp_path / "test.wires.yaml").exists()
    missing = _shielded({1: "A", 2: "A"})
    assert any(d.code == "connector-face" and "cavity 3" in d.message for d in validate(missing))


def test_swapping_physical_halves_changes_diff_and_progress_without_changing_ids():
    a, b = (_shielded(dict.fromkeys((1, 2, 3), side)) for side in "AB")
    keys = []
    for h in (a, b):
        assignment = assign_wire_ids(h, None)
        assert [e.id for e in assignment.entries] == ["NEVER_PRINT"]
        entries = builder_entries_for_script(h)
        assert builder_legacy_progress(h, entries) is None
        keys.append(harness_builder_key(h, assignment.entries, entries))
    assert keys[0] != keys[1]
    changes = json.loads(render_diff(a, b))["changed"]
    assert len(changes) == 2
    assert all("disconnect_pins" in c["fields"] for c in changes)


def test_can_pair_includes_both_rails_and_drain():
    class Unit(Component):
        class J(Connector):
            can = CanBus(1, 2)

    a, b = Unit("A"), Unit("B")
    bus = CanBusLine("Bus", [a.J, b.J])
    disc = Disconnect("Join", mating=_pair(dict.fromkeys((1, 2, 3), "B")))
    disc.between(a.J.can, b.J.can)
    h = Harness("CAN")
    h.autodetect(locals())
    plug, mate = build_faces(h)
    assert [p.markings for p in plug.positions] == [("CAN22SH01B",)] * 3
    assert [p.markings for p in mate.positions] == [("CAN22SH01A",)] * 3


def test_face_diagnostics_for_missing_and_reserved_positions():
    class Unit(Component):
        class J(Connector):
            face = ConnectorFace("Port", (Cavity(1, 0, 0, reserved=True),))
            x = Pin(1)
            y = Pin(2)

    a, b = Unit("A"), Unit("B")
    a.J.x.connect(b.J.x)
    h = Harness("Invalid")
    h.autodetect(locals())
    issues = [d for d in validate(h) if d.code == "connector-face"]
    assert len(issues) == 4 and all(d.severity == "error" for d in issues)
    with pytest.raises(ValueError, match="reserved"):
        build_faces(h)


def test_invalid_geometry():
    with pytest.raises(ValueError, match="Duplicate"):
        ConnectorFace("Plug", (Cavity(1, 0, 0), Cavity("1", 1, 0)))
    with pytest.raises(ValueError, match="Overlapping"):
        ConnectorFace("Plug", (Cavity(1, 0, 0), Cavity(2, 0, 0)))
    with pytest.raises(ValueError, match="finite"):
        Cavity(1, float("inf"), 0)
    with pytest.raises(ValueError, match="unknown"):
        _pair({4: "B"})
    with pytest.raises(ValueError, match="A or B"):
        _pair({1: "C"})
    pair = _pair({})
    with pytest.raises(ValueError, match="mirrored"):
        MatingPair(pair.first, ConnectorFace("Mate", pair.first.cavities), {})


def test_existing_pin_called_face_is_not_housing_metadata():
    class Box(Component):
        class J(Connector):
            face = Pin(1)

    a, b = Box("Left"), Box("Right")
    a.J.face.connect(b.J.face)
    h = Harness("Existing spec")
    h.autodetect(locals())
    assert not validate(h)
    with pytest.raises(ValueError, match="No faces declared"):
        build_faces(h)


def test_axis_unit_views_and_unused_can_ports(repo_root):
    spec = repo_root / "examples/n14ev_axis/avionics_harness.py"
    h = load_spec(spec)
    assign_wire_ids(h, spec, persist=False, check=True)
    sheets = {s.connector: {int(p.number): p for p in s.positions} for s in build_faces(h)}
    assert len(sheets) == 26
    radio = sheets["GTR 205xR - Com Radio"]
    assert radio[35].notes == ("local",)
    assert radio[26].signal == "RS-232 GND"
    assert radio[36].signal == "Speaker Audio Out Low"
    assert sheets["GCO14 - CO Sensor"][4].x == 0
    pfd = "GDU 116NC - PFD, Nav/Com."
    assert sheets[pfd + "J1011"][1].status == "unused"
    assert sheets[pfd + "J1012"][8].status == "reserved"
    assert sheets[pfd + "J1012"][1].x < sheets[pfd + "J1012"][17].x
    assert sheets[pfd + "J1013"][1].x > sheets[pfd + "J1013"][21].x
    assert sheets[pfd + "J1015"][1].x > sheets[pfd + "J1015"][17].x
    assert sheets["GSU 25C - Air Data.J252"][1].notes == ("unmarked",)
    assert sheets["GMU 11 - Magnetometer.J111"][1].x == 0
    assert sheets["GEA24B - Engine Indication.J242"][1].x == 12
    din = sheets["ACK E-04 ELT.DIN"]
    assert [p.number for p in sorted(din.values(), key=lambda p: (p.y, p.x))] == ["4", "1", "3", "2"]


def test_mixed_axis_sheet_width_and_mirrored_rows(repo_root):
    h = load_spec(repo_root / "examples/n14ev_axis/avionics_harness.py")
    sheets = build_faces(h)
    svg = ET.fromstring(render_faces_svg(sheets))
    width = float(svg.get("width"))
    assert width <= 920
    assert "max-width:100%" in svg.get("style")
    circles = iter(svg.findall("{*}circle"))
    for sheet in sheets:
        views = [[next(circles) for _ in sheet.positions] for _ in range(2)]
        for a, b in zip(*views, strict=True):
            assert float(a.get("cx")) + float(b.get("cx")) == pytest.approx(width)
            for point in (a, b):
                assert float(point.get("r")) < float(point.get("cx")) < width - float(point.get("r"))
        first, second = views
        if len(first) <= 15:
            assert first[0].get("cy") == second[0].get("cy")
            assert max(float(p.get("cx")) for p in first) < min(float(p.get("cx")) for p in second)
        else:
            assert max(float(p.get("cy")) for p in first) < min(float(p.get("cy")) for p in second)
