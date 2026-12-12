import json

import pytest

from loome import (
    Bundle,
    BusBar,
    CircuitBreaker,
    Component,
    Fuse,
    FuseBlock,
    Harness,
    Pin,
    SpliceNode,
    assign_wire_ids,
    validate,
)
from loome.bom import build_bom, build_fuse_schedule, trace_loads
from loome.exports import render_fuses_json, render_netlist


class Load(Component):
    feed = Pin(1, "Feed")


@pytest.mark.parametrize("reversed_wiring", [True, False])
def test_shared_supply_is_not_a_protected_load(reversed_wiring, tmp_path):
    rail = BusBar("main")
    fuse, breaker = Fuse("F"), CircuitBreaker("CB")
    a, b = Load("A"), Load("B")
    for source, dest in [(rail, fuse.supply), (rail, breaker.supply), (fuse, a.feed), (breaker, b.feed)]:
        if reversed_wiring:
            dest.connect(source)
        else:
            source.connect(dest)
    harness = Harness("Shared")
    harness.autodetect({"rail": rail})
    assert not validate(harness)
    spec = tmp_path / "spec.py"
    assign_wire_ids(harness, spec)
    assign_wire_ids(harness, spec, check=True, persist=False)
    graph = harness.resolve()
    assert graph.path_between(a.feed, b.feed) is None
    assert graph.path_between(rail, fuse.supply)
    assert len(build_bom(harness).wires) == 4
    assert "SupplyTerminal" not in build_bom(harness).terminals_by_type
    rows = json.loads(render_fuses_json(build_fuse_schedule(harness), harness))["entries"]
    assert {row["id"]: [load["label"] for load in row["loads"]] for row in rows} == {"F": ["A.Feed"], "CB": ["B.Feed"]}
    for row in rows:
        assert row["output_wire_ids"] == [row["wire_id"]]
        assert len(row["supply_wire_ids"]) == 1
        assert row["wire_id"] not in row["supply_wire_ids"]
    terminals = {t["key"]: t for t in json.loads(render_netlist(harness))["terminals"]}
    assert {terminals[t["device"]]["id"] for t in terminals.values() if t.get("side") == "supply"} == {"F", "CB"}


def test_multiple_load_wires_do_not_choose_an_arbitrary_first_wire():
    f, a, b = Fuse("F"), Load("A"), Load("B")
    f.connect(a.feed)
    b.feed.connect(f)
    h = Harness("Branches")
    h.autodetect(locals())
    assert not validate(h)
    wire, loads = trace_loads(f, h)
    assert wire is None
    assert [load.label for load in loads] == ["A.Feed", "B.Feed"]


def test_protection_faults_and_cascaded_devices():
    f, cb, load = Fuse("F"), CircuitBreaker("CB"), Load("A")
    main = BusBar("main")
    junction = SpliceNode("J")
    main >> f.supply
    f >> cb.supply
    cb >> junction
    junction >> load.feed
    h = Harness("Cascade")
    h.autodetect(locals())
    assert not validate(h)
    assert [entry.label for entry in trace_loads(f, h)[1]] == ["CB supply"]
    aux = BusBar("aux")
    aux >> f.supply
    h.autodetect(locals())
    f >> junction
    main >> junction
    assert {d.code for d in validate(h)} == {"multiple-supply-wires", "multiple-protected-feeds", "protection-bypass"}


def test_supply_follows_device_attachment_and_is_private_to_block():
    class Panel(FuseBlock):
        fuse = Fuse("F")

    Panel.fuse.supply
    a, b = Panel("A"), Panel("B")
    assert a.fuse.supply is not b.fuse.supply
    assert a.fuse.supply.device is a.fuse
    main = BusBar("main")
    wire = main.connect(a.fuse.supply)
    bundle = Bundle("route")
    leg = bundle.breakout("root")
    leg.attach(main, leg_length=2)
    leg.attach(a.fuse, leg_length=3)
    h = Harness("Panel")
    h.autodetect(locals())
    assert h.resolved_length(wire) == 5
