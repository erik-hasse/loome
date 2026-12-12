import json
import re

import pytest

from loome import (
    Component,
    GroundSymbol,
    Harness,
    Pin,
    Shield,
    SpliceNode,
    assign_wire_ids,
    build_checks,
    load_spec,
    select_work,
)
from loome.exports import render_netlist
from loome.labels import _batches, render_labels
from loome.renderers.worksheet import render_worksheet
from loome.revisions import render_diff
from loome.terminations import render_terminations


def test_selection_and_reversed_contact(repo_root):
    harness = load_spec(repo_root / "examples/connector_faces.py")
    work = select_work(harness, bundle="Panel")
    assert set(work.cuts) == {"OUTA", "RETURNB", "FEEDA"}
    assert {r["length"] for r in work.cuts.values()} == {23}
    checks = build_checks(work)
    assert [c.end for c in checks if c.runs == ("RETURNB",)] == ["D1 · Panel plug · cavity 2"]
    assert sum(c.kind == "isolation" for c in checks) == 3
    with pytest.raises(ValueError, match="outside"):
        select_work(harness, bundle="Panel", runs=["OUTA", "OUTB"])
    with pytest.raises(ValueError, match="bundle"):
        select_work(harness, bundle="Missing")
    remote = select_work(harness, runs=["OUTB"])
    assert render_labels(remote, copies=1).splitlines() == ["label,copies", "OUTB,1"]
    with pytest.raises(ValueError, match="copies"):
        render_labels(remote, copies=0)
    with pytest.raises(ValueError, match="finite"):
        render_labels(remote, "html", width_mm=float("nan"))


def test_records_follow_display_order_and_escape_metadata(repo_root):
    harness = load_spec(repo_root / "examples/partial_routing.py")
    harness.name = "</script><b>&"
    work = select_work(harness)
    page = render_worksheet(work, isolation=True)
    assert harness.name not in page
    data = json.loads(page.split('id="manifest">')[1].split("</script>")[0])
    assert data["harness"] == harness.name
    assert [c["kind"] for c in data["checks"]] == ["continuity"] * 7 + ["review"] * 2 + ["isolation"] * 9
    assert re.findall(r'aria-label="Result (\d+)"', page) == list(map(str, range(1, 19)))
    assert "Isolation candidates" not in render_worksheet(work)
    assert "Panel opening" in page
    assert 'aria-label="Cut SENSE" disabled' in page
    assert "cavity 4" in page


def test_spliced_pins_are_not_isolation_candidates():
    class Box(Component):
        one = Pin(1, "One")
        two = Pin(2, "Two")

    box = Box("Box")
    splice = SpliceNode("S1")
    box.one.connect(splice)
    box.two.connect(splice)
    harness = Harness("Splice")
    harness.autodetect(locals())
    work = select_work(harness)
    assert [c.kind for c in build_checks(work)] == ["continuity", "continuity"]
    assert "Splices &amp; terminals" in render_worksheet(work)


def test_rhino_batches_never_fill_gaps_or_roll_over():
    labels = ["W07", "W08", "W09", "W10", "W12", "W13A", "W13B"]
    assert list(_batches(labels)) == [(labels[:3], 3), (["W10"], None), (["W12"], None), (labels[-2:], 4)]


@pytest.mark.parametrize("variant", ["axis", "g3x"])
def test_installed_markings_and_cable_checks(repo_root, variant):
    spec = repo_root / f"examples/n14ev_{variant}/avionics_harness.py"
    harness = load_spec(spec)
    assign_wire_ids(harness, spec, persist=False, check=True)
    work = select_work(harness)
    queue = json.loads(render_labels(work, "json"))["labels"]
    assert {item["label"] for item in queue} == {k for k in work.cuts if not k.startswith("AD22SH20")}
    assert {"AD22W18B", "LGHT14B18", "LGHT14B19"} <= {item["label"] for item in queue}
    assert all(item["copies"] == 2 for item in queue)
    for fmt in ("rhino", "html", "csv"):
        assert "AD22SH20" not in render_labels(work, fmt)
    oat = select_work(harness, runs=["AD22SH20B"])
    with pytest.raises(ValueError, match="No printable"):
        render_labels(oat)
    assert "Unmarked" in render_worksheet(oat)
    checks = build_checks(work, isolation=False)
    assert any(c.runs == ("AD22W18B",) and c.end == "Left Wing Root · run side B · cavity 5" for c in checks)
    assert {
        c.signal: c.end.split()[-1] for c in checks if "Right Wing Root" in c.end and c.signal.startswith("CAN ")
    } == {"CAN high": "6", "CAN low": "7"}


def test_axis_dual_feeds(repo_root):
    spec = repo_root / "examples/n14ev_axis/avionics_harness.py"
    h = load_spec(spec)
    assign_wire_ids(h, spec, persist=False, check=True)
    work = select_work(h, runs=["AD22R07B", "AD22R08B"])
    checks = build_checks(work, isolation=False)
    page = render_worksheet(work)
    for run, block, cavity in [("AD22R07B", "Left Dual:GMU11", 5), ("AD22R08B", "Right Dual:GMU11", 6)]:
        assert block in work.cuts[run]["to"]
        assert block in page
        assert any(block in c.start and c.end.endswith(f"cavity {cavity}") for c in checks if c.runs == (run,))


def test_axis_elt_cable_and_test_lead(repo_root):
    spec = repo_root / "examples/n14ev_axis/avionics_harness.py"
    h = load_spec(spec)
    assign_wire_ids(h, spec, persist=False, check=True)
    work = select_work(h, runs=["EMR22SH07", "EMR24W08"])
    assert work.cuts["EMR22SH07"]["conductors"] == 3
    assert work.cuts["EMR22SH07"]["has_drain"]
    assert work.cuts["EMR24W08"]["gauge"] == 24
    assert render_labels(work).splitlines().count("EMR22SH07,2") == 1
    checks = build_checks(work, isolation=False)
    by_pin = {c.start: c.end for c in checks if c.start.startswith("ACK E-04 ELT.DIN · pin")}
    for pin, target in enumerate(["SingleFeedBlock:elt", "test lead (4 in)", "GND", "J1012 · pin 30"], 1):
        assert target in by_pin[f"ACK E-04 ELT.DIN · pin {pin}"]


def test_single_cable_fanout_preserves_individual_terminations():
    class Device(Component):
        signal = Pin(1, "Signal")
        ground = Pin(2, "Ground")

    source, display = Device("Sensor"), Device("Panel")
    with Shield(single_cable=True):
        source.signal >> display.signal
        source.ground >> GroundSymbol("Panel ground", label="Panel ground")
    h = Harness("Fan-out")
    h.autodetect(locals())
    work = select_work(h)
    (cut,) = work.cuts.values()
    assert cut["conductors"] == 2 and cut["to"] == "Panel.Signal"
    assert {c.end for c in build_checks(work, isolation=False)} == {"Panel · pin 1", "Panel ground"}


@pytest.mark.parametrize("variant", ["axis", "g3x"])
def test_position_light_shields_are_returns_but_tail_is_a_screen(repo_root, variant):
    spec = repo_root / f"examples/n14ev_{variant}/avionics_harness.py"
    h = load_spec(spec)
    assign_wire_ids(h, spec, persist=False, check=True)
    work = select_work(h)
    checks = build_checks(work, isolation=False)
    returns = {c.runs[0]: c for c in checks if c.signal == "Shield return"}
    assert len(returns) == 4
    for base, side, controller_pin, root, cavity in [
        ("LGHT22SH01", "Left", 2, "Left Wing Root", 10),
        ("LGHT22SH02", "Right", 14, "Right Wing Root A", 12),
    ]:
        for suffix, expected in [
            ("A", f"FlyLeds Essentials Controller · pin {controller_pin}"),
            ("B", f"{side} Position & Strobe · pin P-"),
        ]:
            label = base + suffix
            check = returns[label]
            assert check.kind == "continuity"
            assert check.start == expected
            assert check.end == f"{root} · run side {suffix} · cavity {cavity}"
            assert work.cuts[label]["conductors"] == 3
            assert [c.kind for c in checks if label in c.runs] == ["continuity"] * 4
            page = render_worksheet(select_work(h, runs=[label]))
            assert "Shield return" in page and f"cavity {cavity}" in page
            assert "Confirm bonding and floating ends" not in page
    assert any(c.kind == "review" and "Tail +ve" in c.start and c.end == "Shield / drain" for c in checks)
    terms = json.loads(render_terminations(h, "json"))["terminations"]
    assert {r["wire_id"] for r in terms if r["gauge"] == "shield"} == returns.keys()
    links = [s for s in json.loads(render_netlist(h))["segments"] if s["conductor_id"] == "Shield return"]
    assert len(links) == 2
    assert {key for link in links for key in link["runs"]} == returns.keys()


def test_return_path_is_opt_in_and_preserves_cable_identity():
    class Box(Component):
        signal = Pin(1)
        drain = Pin(2)

    def model(functional):
        a, b = Box("A"), Box("B")
        with Shield(label="DATA", drain=a.drain, drain_remote=b.drain, return_path=functional):
            a.signal >> b.signal
        h = Harness("Return")
        h.autodetect(locals())
        work = select_work(h)
        assert list(work.cuts) == ["DATA"] and work.cuts["DATA"]["conductors"] == 1
        graph = work.plan.graph
        assert bool(graph.path_between(a.drain, b.drain)) is functional
        assert graph.path_between(a.signal, b.drain) is None
        assert [c.kind for c in build_checks(work, isolation=False)] == [
            "continuity",
            "continuity" if functional else "review",
        ]
        return h

    screen, functional = model(False), model(True)
    change = json.loads(render_diff(screen, functional))["changed"]
    assert change[0]["fields"]["shield_return"]["after"] == ["A[2]", "B[2]"]
    with pytest.raises(ValueError, match="two distinct"):
        Shield(drain=Box("Only").drain, return_path=True)
