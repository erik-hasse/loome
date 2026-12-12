"""Installed wing identities. Never regenerate these from a changed harness."""

import json
from pathlib import Path

import pytest

from loome import assign_wire_ids, load_spec, plan_fabrication
from loome.exports import render_cut_list
from loome.layout.engine import layout
from loome.renderers.builder import builder_entries_for_script
from loome.renderers.svg import render


@pytest.mark.parametrize("example", ["n14ev_axis", "n14ev_g3x"])
def test_wing_registry_and_physical_sides(example, tmp_path):
    root = Path(__file__).resolve().parents[1]
    expected = json.loads((root / "tests" / "fixtures" / f"{example}_wings.json").read_text())
    spec = root / "examples" / example / "avionics_harness.py"
    harness = load_spec(spec)
    assignment = assign_wire_ids(harness, spec, persist=False, check=True)
    # Retired Axis ELT switch feed and multi-destination cable. No wing IDs may retire.
    retired = {"EMR22R06", "EMR22SH02"} if example == "n14ev_axis" else set()
    assert {entry.id for entry in assignment.orphans} == retired
    fingerprints = {e.id: e.fingerprint for e in assignment.entries}
    for label, fingerprint in expected["labels"].items():
        assert fingerprints[label] == fingerprint
    plan = plan_fabrication(harness)
    pins = {d.id: {pin.pin: pin.wire_id for pin in d.pins} for d in plan.disconnects}
    for name, mapping in expected["pins"].items():
        assert pins[name] == mapping
    runs = {run["id"]: run for run in json.loads(render_cut_list(harness, "json"))["runs"]}
    for label, ends in expected["sides"].items():
        assert [runs[label]["from"], runs[label]["to"]] == ends

    assert runs["AD22W18B"]["from"] == "Left Wing Root:5"
    assert runs["AD22W18B"]["to"].endswith("Pitot Heat.Signal")
    for label, side in [("LGHT14B18", "Left"), ("LGHT14B19", "Right")]:
        assert runs[label]["from"] == f"{side} 7 Stars.Ground"
        assert runs[label]["label"] == label
    assert runs["AD22SH20A"]["label"] == runs["AD22SH20B"]["label"] == ""
    entries = builder_entries_for_script(harness)
    assert {e["label"] for e in entries} == runs.keys()
    assert len({e["run_key"] for e in entries}) == len(runs)
    svg = tmp_path / "wings.svg"
    render(harness, layout(harness), svg, builder=True)
    text = svg.read_text()
    for label in ("AD22W18B", "LGHT14B18", "LGHT14B19"):
        assert label in text
    assert "AD22SH20" not in text and "unlabeled" in text
