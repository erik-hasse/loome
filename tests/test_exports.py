from __future__ import annotations

import csv
import io
import json

import pytest

from loome import Bundle, BusBar, Component, Connector, Disconnect, Fuse, Harness, Pin, Shield
from loome.bom import build_bom, build_fuse_schedule
from loome.exports import render_bom_json, render_cut_list, render_fuses_json, render_netlist
from loome.wire_ids import assign_wire_ids


@pytest.fixture
def export_harness() -> Harness:
    class Box(Component):
        class J1(Connector):
            feed = Pin(1)
            aux = Pin(2)

    left = Box("Left")
    right = Box("Right")
    bus = BusBar("MAIN", "Main Bus")
    fuse = Fuse("F1", "Avionics", 3)
    bus.connect(fuse, wire_id="FEED")
    fuse.connect(left.J1.feed)
    left.J1.aux.connect(right.J1.aux, wire_id="AUX")

    disconnect = Disconnect("D1")
    disconnect.between(left.J1.aux, right.J1.aux)
    bundle = Bundle("Main")
    root = bundle.breakout("root")
    end = bundle.breakout("end", after=root, length=20)
    root.attach(left.J1, leg_length=2)
    root.attach(disconnect, leg_length=5)
    end.attach(right.J1, leg_length=3)

    harness = Harness("Export Fixture", length_unit="cm")
    harness.autodetect(locals())
    assign_wire_ids(harness, None)
    return harness


def test_cut_list_uses_physical_runs_in_both_formats(export_harness):
    payload = json.loads(render_cut_list(export_harness, "json"))
    runs = {row["id"]: row for row in payload["runs"]}
    csv_rows = {row["id"]: row for row in csv.DictReader(io.StringIO(render_cut_list(export_harness)))}
    assert runs.keys() == csv_rows.keys()
    assert (runs["AUXA"]["side"], runs["AUXA"]["length"]) == ("A", 7)
    assert (runs["AUXB"]["side"], runs["AUXB"]["length"]) == ("B", 28)
    assert runs["FEED"]["length"] is None
    assert csv_rows["FEED"]["length"] == ""
    assert payload["length_unit"] == csv_rows["AUXA"]["length_unit"] == "cm"


def test_netlist_links_segments_and_attachments_to_entities(export_harness):
    graph = json.loads(render_netlist(export_harness))
    entities = {
        row["key"]: row
        for kind in ("components", "connectors", "pins", "terminals", "disconnects")
        for row in graph[kind]
    }
    aux = next(row for row in graph["segments"] if row["wire_id"] == "AUX")
    assert aux["runs"] == ["AUXA", "AUXB"]
    assert entities[aux["from"]]["number"] == entities[aux["to"]]["number"] == 2
    assert entities[aux["disconnect"]]["id"] == "D1"
    feed = next(row for row in graph["segments"] if row["wire_id"] == "FEED")
    assert (entities[feed["from"]]["id"], entities[feed["to"]]["id"]) == ("MAIN", "F1")
    assert feed["runs"] == ["FEED"]
    root, end = graph["bundles"][0]["breakouts"]
    assert end["parent"] == root["id"]
    assert entities[end["attachments"][0]["target"]]["name"] == "J1"


def test_json_bom_and_fuses_keep_numeric_lengths_and_structured_loads(export_harness):
    bom = json.loads(render_bom_json(build_bom(export_harness), export_harness))
    assert bom["connectors"][0]["pins"] == 2
    assert {row["wire_id"] for row in bom["wires"]} >= {"AUXA", "AUXB", "FEED"}
    schedule = json.loads(render_fuses_json(build_fuse_schedule(export_harness), export_harness))
    fuse = schedule["entries"][0]
    assert (fuse["id"], fuse["kind"], fuse["amps"]) == ("F1", "fuse", 3)
    assert fuse["wire_length"] is None
    assert {"kind": "pin", "label": "Left.J1.Feed"} in fuse["loads"]


def test_unmarked_cable_retains_tracking_id_and_netlist_conductors():
    source = BusBar("Source")
    load = Fuse("Load")
    with Shield(label="OAT", marked=False):
        source.connect(load)
    harness = Harness("Unmarked")
    harness.autodetect({"source": source, "load": load})
    assign_wire_ids(harness, None)

    netlist = json.loads(render_netlist(harness))
    (run,) = netlist["runs"]
    assert (run["id"], run["label"], run["kind"]) == ("OAT", "", "cable")
    assert netlist["segments"][0]["runs"] == ["OAT"]
    (row,) = list(csv.DictReader(io.StringIO(render_cut_list(harness))))
    assert row["label"] == ""
