import json

import pytest

from loome import Component, Disconnect, DisconnectPin, GroundSymbol, Harness, Pin, Shield, assign_wire_ids
from loome.bom import build_bom
from loome.exports import render_cut_list, render_netlist
from loome.renderers.builder import builder_entries_for_script
from loome.revisions import render_diff
from loome.wire_ids import harness_builder_key


@pytest.mark.parametrize("alias", [1, "1"])
def test_duplicate_cavities_and_inherited_overrides(alias):
    class Base(Disconnect):
        power = DisconnectPin(1)

    class Conflict(Base):
        ground = DisconnectPin(alias)

    with pytest.raises(ValueError, match="already has a pin"):
        Conflict("D")

    class Replacement(Base):
        power = DisconnectPin(2)
        ground = DisconnectPin(alias)

    disc = Replacement("D", max_pins=2)
    assert disc[alias] is disc.ground
    assert disc[2] is disc.power


def test_dynamic_cavity_cannot_alias_declaration():
    class D(Disconnect):
        power = DisconnectPin("1")

    class Box(Component):
        p = Pin(1)

    a, b = Box("a"), Box("b")
    disc = D("D")
    with pytest.raises(ValueError, match="already has a pin"):
        disc.between(a.p, b.p, pins=[1])
    assert disc.between(a.p, b.p)[0].number == 2


def test_swapping_two_conductors_changes_both_sides_and_builder_plan():
    class Box(Component):
        p = Pin(1)
        q = Pin(2)

    class D(Disconnect):
        first = DisconnectPin(1)
        second = DisconnectPin(2)

    def revision(swapped):
        a, b = Box("a"), Box("b")
        with Shield(label="DATA"):
            a.p.connect(b.p)
            a.q.connect(b.q)
        disc = D("D")
        first, second = (disc.second, disc.first) if swapped else (disc.first, disc.second)
        first.between(a.p, b.p)
        second.between(a.q, b.q)
        harness = Harness("Pair")
        harness.autodetect(locals())
        assignment = assign_wire_ids(harness, None)
        return harness, harness_builder_key(harness, assignment.entries, builder_entries_for_script(harness))

    before, key = revision(False)
    after, changed_key = revision(True)
    assert key != changed_key
    changes = json.loads(render_diff(before, after))["changed"]
    assert {r["id"] for r in changes} == {"DATAA", "DATAB"}
    for row in changes:
        pins = row["fields"]["disconnect_pins"]
        assert pins["before"][0]["conductor"] == pins["after"][1]["conductor"]
        assert pins["before"][2]["conductor"] == pins["after"][2]["conductor"] == "drain"


@pytest.mark.parametrize("shielded", [False, True])
def test_class_defaults_keep_harness_scoped_ids(shielded, tmp_path):
    class Box(Component):
        p = Pin(1)

    ground = GroundSymbol("G")
    if shielded:
        with Shield():
            template = Box.p.connect(ground)
    else:
        template = Box.p.connect(ground)

    def make(system):
        node = Box("Box")
        h = Harness("Test", default_system=system)
        h.autodetect({"node": node, "ground": ground})
        return h

    first, second = make("AD"), make("LGHT")
    path = tmp_path / "first.py"
    initial = assign_wire_ids(first, path)
    original = render_cut_list(first, "json")
    other = assign_wire_ids(second, None)
    assert initial.plan.graph.segments[0] is not other.plan.graph.segments[0]
    assert not template.wire_id
    assert initial.entries[0].id.startswith("AD")
    assert other.entries[0].id.startswith("LGHT")
    assert render_cut_list(first, "json") == original
    assert builder_entries_for_script(first)[0]["label"] == initial.entries[0].id
    assert json.loads(render_netlist(first))["segments"][0]["wire_id"] == initial.entries[0].id
    assert assign_wire_ids(first, path, persist=False, check=True).entries == initial.entries


@pytest.mark.parametrize("mixed", [True, False])
def test_local_shield_members_never_become_runs(mixed):
    class Box(Component):
        p = Pin(1)
        q = Pin(2)

    a, b = Box("a"), Box("b")
    ground = GroundSymbol("G", local=True)
    with Shield(label="DATA"):
        a.q.connect(ground)
        if mixed:
            a.p.connect(b.p)
    harness = Harness("Test")
    harness.autodetect(locals())
    assigned = assign_wire_ids(harness, None)
    labels = ["DATA"] if mixed else []
    assert [e.id for e in assigned.entries] == labels
    assert [c.cable_id for c in build_bom(harness).shielded_cables] == labels
    assert [e["label"] for e in builder_entries_for_script(harness)] == labels
    assert [r["id"] for r in json.loads(render_cut_list(harness, "json"))["runs"]] == labels
    local = next(s for s in json.loads(render_netlist(harness))["segments"] if s["local"])
    assert not local["wire_id"] and not local["runs"]
    if mixed:
        disc = Disconnect("D")
        disc.between(a.p, b.p)
        harness.add(disc)
        assert len(assign_wire_ids(harness, None).plan.disconnects[0].pins) == 2
