from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from loome.bom import build_bom
from loome.cli import _load_harness
from loome.renderers.builder import builder_entries_for_script


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        # -P keeps the subprocess from implicitly adding the repository root
        # to sys.path, matching an installed `loome` console entry point.
        [sys.executable, "-P", "-m", "loome.cli", *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _write_bundle_spec(tmp_path: Path) -> Path:
    spec = tmp_path / "bundle_spec.py"
    spec.write_text(
        textwrap.dedent(
            """
            from loome import Bundle, Component, Connector, Fuse, GroundSymbol, Harness, Pin


            class Source(Component):
                class J1(Connector):
                    pwr = Pin(1, "Power Out")
                    gnd = Pin(2, "Ground")


            class Load(Component):
                class J1(Connector):
                    pwr = Pin(1, "Power In")
                    gnd = Pin(2, "Ground")


            source = Source("Source")
            load = Load("Load")
            fuse = Fuse("F1", amps=5)
            gnd = GroundSymbol("GND")

            source.J1.pwr >> fuse
            fuse >> load.J1.pwr
            source.J1.gnd >> gnd
            load.J1.gnd >> gnd

            main = Bundle("Main")
            left = main.breakout("left")
            right = main.breakout("right", after=left, length=12)
            left.attach(source.J1, leg_length=2)
            left.attach(fuse, leg_length=1)
            right.attach(load.J1, leg_length=3)
            left.attach(gnd, leg_length=1)

            harness = Harness("CLI Fixture")
            """
        )
    )
    return spec


def _write_invalid_bundle_spec(tmp_path: Path) -> Path:
    spec = tmp_path / "invalid_bundle_spec.py"
    spec.write_text(
        textwrap.dedent(
            """
            from loome import Bundle, Component, Connector, Harness, Pin


            class Box(Component):
                class J1(Connector):
                    sig = Pin(1, "Signal")


            a = Box("A")
            b = Box("B")
            a.J1.sig >> b.J1.sig

            main = Bundle("Main")
            root = main.breakout("root")
            root.attach(a.J1, leg_length=1)

            harness = Harness("Invalid CLI Fixture")
            """
        )
    )
    return spec


def _write_disconnect_spec(tmp_path: Path) -> Path:
    spec = tmp_path / "disconnect_spec.py"
    spec.write_text(
        textwrap.dedent(
            """
            from loome import Component, Connector, Disconnect, DisconnectPin, Fuse, Harness, Pin, SpliceNode


            class Box(Component):
                class J1(Connector):
                    pwr = Pin(1, "Power")
                    aux = Pin(2, "Aux")


            class Mate(Disconnect):
                pwr = DisconnectPin(1, "Power")


            a = Box("A")
            b = Box("B")
            fuse = Fuse("F1", "Main", 5)
            splice = SpliceNode("S1", label="Aux Splice")
            a.J1.pwr >> b.J1.pwr
            a.J1.aux >> splice
            splice >> fuse
            mate = Mate("DC1")
            aux_mate = Mate("DC2")
            mate.pwr.between(a.J1.pwr, b.J1.pwr)
            aux_mate.pwr.between(splice, fuse)

            harness = Harness("Disconnect CLI Fixture")
            """
        )
    )
    return spec


def _write_can_disconnect_spec(tmp_path: Path) -> Path:
    spec = tmp_path / "can_disconnect_spec.py"
    spec.write_text(
        textwrap.dedent(
            """
            from loome import CanBus, CanBusLine, Component, Connector, Disconnect, Harness


            class Node(Component):
                def can_terminate(self):
                    pass

                class J1(Connector):
                    can = CanBus(1, 2)


            a = Node("A")
            b = Node("B")
            bus = CanBusLine("CAN", devices=[a.J1, b.J1])
            mate = Disconnect("DC1")
            mate.between(a.J1.can, b.J1.can)

            harness = Harness("CAN Disconnect CLI Fixture")
            """
        )
    )
    return spec


def test_cli_bom_and_fuses_emit_nonempty_outputs(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)

    bom = _run_cli("bom", str(spec))
    assert bom.returncode == 0, bom.stderr
    assert "# Bill of Materials" in bom.stdout
    assert "F1" in bom.stdout

    fuses = _run_cli("fuses", str(spec))
    assert fuses.returncode == 0, fuses.stderr
    assert "# Fuse / CB Schedule" in fuses.stdout
    assert "F1" in fuses.stdout


def test_cli_bundle_renders_svg(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)
    output = tmp_path / "bundle.svg"

    result = _run_cli("bundle", str(spec), "-o", str(output))

    assert result.returncode == 0, result.stderr
    assert output.exists()
    assert "<svg" in output.read_text()


def test_cli_validate_exits_zero_for_resolved_bundle(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)

    result = _run_cli("validate", str(spec))

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "OK"


def test_cli_validate_exits_nonzero_for_unresolved_bundle(tmp_path: Path):
    spec = _write_invalid_bundle_spec(tmp_path)

    result = _run_cli("validate", str(spec))

    assert result.returncode == 1
    assert "one end unattached" in result.stderr


def test_cli_render_directory_outputs_one_svg_per_component(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)
    output_dir = tmp_path / "schematics"

    result = _run_cli("render", str(spec), "-o", str(output_dir))

    assert result.returncode == 0, result.stderr
    svgs = sorted(p.name for p in output_dir.glob("*.svg"))
    assert svgs == ["Load.svg", "Source.svg"]


def test_cli_defaults_leave_wire_id_sidecar_untouched(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)

    result = _run_cli("bom", str(spec))

    assert result.returncode == 0, result.stderr
    assert not spec.with_suffix(".wires.yaml").exists()


def test_cli_write_wire_ids_updates_sidecar(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)

    result = _run_cli("bom", str(spec), "--write-wire-ids")

    assert result.returncode == 0, result.stderr
    sidecar = spec.with_suffix(".wires.yaml")
    assert sidecar.exists()
    assert "wires:" in sidecar.read_text()


def test_cli_defaults_use_existing_wire_id_sidecar_without_rewriting(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)
    sidecar = spec.with_suffix(".wires.yaml")
    write_result = _run_cli("bom", str(spec), "--write-wire-ids")
    assert write_result.returncode == 0, write_result.stderr

    data = yaml.safe_load(sidecar.read_text())
    data["wires"][0]["id"] = "CUSTOM01"
    sidecar.write_text(yaml.safe_dump(data, sort_keys=False))
    before = sidecar.read_text()

    result = _run_cli("bom", str(spec))

    assert result.returncode == 0, result.stderr
    assert "CUSTOM01" in result.stdout
    assert sidecar.read_text() == before


def test_cli_check_wire_ids_fails_when_sidecar_would_change(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)

    result = _run_cli("bom", str(spec), "--check-wire-ids")

    assert result.returncode == 1
    assert "wire ID sidecar would change" in result.stderr
    assert not spec.with_suffix(".wires.yaml").exists()


def test_cli_builder_render_directory_outputs_index_and_metadata(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)
    output_dir = tmp_path / "schematics"

    result = _run_cli("render", str(spec), "-o", str(output_dir), "--builder")

    assert result.returncode == 0, result.stderr
    assert (output_dir / "index.html").exists()
    assert not (output_dir / "Load.html").exists()
    assert not (output_dir / "Source.html").exists()
    svg = (output_dir / "Load.svg").read_text()
    html = (output_dir / "index.html").read_text()
    assert "data-seg-id" in svg
    assert "loome-builder-progress" in html
    assert "loome-builder-progress-fill" in html
    assert "loome-builder-export-progress" in html
    assert "bundle_spec.progress.json" in html
    assert "const BUILDER_SINGLE_PAGE = false;" in html
    assert "builder-state.json" not in html
    assert "loome-builder-import-progress" in html
    assert "loome-builder-checklist" in html
    assert "<svg" in html
    assert "contentDocument" not in html
    assert "<object" not in html
    assert '<select id="loome-builder-component"' in html
    assert '<option value="Load">Load</option>' in html
    assert "--builder-jump-offset: 88px" in html
    assert "calc(100cqh - var(--builder-jump-offset))" in html
    assert "<nav>" not in html
    assert "event.target.closest('a.pin-link')" in html
    assert "BUILDER_PIN_INDEX" in html
    assert "showComponent(component, targetId, 'push')" in html
    assert "setupStickyHeaders()" in html
    assert "scrollRoot.addEventListener('scroll', updateStickyHeaders" in html
    assert "scrollToTarget(targetId)" in html
    assert "rootBox.top - jumpOffset" in html
    assert "scrollIntoView" not in html
    assert "history.pushState" in html
    assert "popstate" in html
    assert "loome-builder-progress" not in svg
    assert not spec.with_suffix(".wires.yaml").exists()


def test_cli_builder_single_file_dropdown_jumps_to_components(tmp_path: Path):
    spec = _write_bundle_spec(tmp_path)
    output = tmp_path / "full.svg"

    result = _run_cli("render", str(spec), "-o", str(output), "--builder")

    assert result.returncode == 0, result.stderr
    html = (tmp_path / "index.html").read_text()
    assert output.exists()
    assert "const BUILDER_SINGLE_PAGE = true;" in html
    assert '<option value="Source" data-target="sh-comp-' in html
    assert '<option value="Load" data-target="sh-comp-' in html
    assert '<option value="full">' not in html
    assert "view.hidden = !BUILDER_SINGLE_PAGE" in html
    assert "option?.dataset.target" in html
    assert "window.scrollY" not in output.read_text()
    assert "window.scrollY" not in html


def test_cli_builder_splits_disconnect_sides(tmp_path: Path):
    spec = _write_disconnect_spec(tmp_path)
    output_dir = tmp_path / "schematics"

    result = _run_cli("render", str(spec), "-o", str(output_dir), "--builder")

    assert result.returncode == 0, result.stderr
    html = (output_dir / "index.html").read_text()
    assert '"run_key": "' in html
    assert '-a"' in html
    assert '-b"' in html
    assert "BUILDER_ENTRIES.map(entry => entry.run_key)" in html

    harness = _load_harness(spec, persist_wire_ids=False)
    entry_keys = {entry["run_key"] for entry in builder_entries_for_script(harness)}
    svg_keys = set()
    for svg_path in output_dir.glob("*.svg"):
        svg_keys.update(re.findall(r'data-seg-id="([^"]+)"', svg_path.read_text()))
    assert svg_keys <= entry_keys
    assert any(key.endswith("-a") for key in svg_keys)
    assert any(key.endswith("-b") for key in svg_keys)


def test_cli_builder_uses_split_can_disconnect_keys(tmp_path: Path):
    spec = _write_can_disconnect_spec(tmp_path)
    output_dir = tmp_path / "schematics"

    result = _run_cli("render", str(spec), "-o", str(output_dir), "--builder")

    assert result.returncode == 0, result.stderr
    harness = _load_harness(spec, persist_wire_ids=False)
    can_entries = [entry for entry in builder_entries_for_script(harness) if entry["run_key"].endswith(("-a", "-b"))]
    assert len(can_entries) == 2
    can_keys = {entry["run_key"] for entry in can_entries}
    base_keys = {key.removesuffix("-a").removesuffix("-b") for key in can_keys}

    svg_keys = set()
    for svg_path in output_dir.glob("*.svg"):
        svg_keys.update(re.findall(r'data-seg-id="([^"]+)"', svg_path.read_text()))
    assert can_keys <= svg_keys
    assert svg_keys.isdisjoint(base_keys)


def test_cli_minimal_example_smoke(repo_root: Path, tmp_path: Path):
    spec = (repo_root / "examples/minimal.py").resolve()
    output = tmp_path / "minimal.svg"

    validate_result = _run_cli("validate", str(spec))
    bom_result = _run_cli("bom", str(spec))
    render_result = _run_cli("render", str(spec), "-o", str(output))

    assert validate_result.returncode == 0, validate_result.stderr
    assert validate_result.stdout.strip() == "OK"
    assert bom_result.returncode == 0, bom_result.stderr
    assert "## Wires & cables" in bom_result.stdout
    assert render_result.returncode == 0, render_result.stderr
    assert output.exists()


@pytest.mark.parametrize("example", ["n14ev_axis", "n14ev_g3x"])
def test_builder_entry_count_matches_bom_rows_for_n14ev_examples(repo_root: Path, tmp_path: Path, example: str):
    spec = (repo_root / "examples" / example / "avionics_harness.py").resolve()
    harness = _load_harness(spec, persist_wire_ids=False)

    bom = build_bom(harness)
    entries = builder_entries_for_script(harness)

    assert len(entries) == len(bom.wires) + len(bom.shielded_cables)
    assert len({entry["run_key"] for entry in entries}) == len(entries)

    output_dir = tmp_path / example
    result = _run_cli("render", str(spec), "-o", str(output_dir), "--builder")
    assert result.returncode == 0, result.stderr

    entry_keys = {entry["run_key"] for entry in entries}
    svg_keys: set[str] = set()
    for svg_path in output_dir.glob("*.svg"):
        svg_keys.update(re.findall(r'data-seg-id="([^"]+)"', svg_path.read_text()))
    assert svg_keys <= entry_keys


def test_reports_and_revision_comparison(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    for command, field in [
        ("cut-list", "runs"),
        ("terminations", "terminations"),
        ("bom", "wires"),
        ("fuses", "entries"),
        ("netlist", "segments"),
    ]:
        flags = [] if command == "netlist" else ["--format", "json"]
        result = _run_cli(command, str(spec), *flags)
        assert result.returncode == 0, result.stderr
        assert field in json.loads(result.stdout)
    diff = _run_cli("diff", str(spec), str(spec))
    assert diff.returncode == 0, diff.stderr
    assert all(not json.loads(diff.stdout)[key] for key in ("added", "removed", "changed"))


def test_directory_collision_preflight(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    spec.write_text(spec.read_text().replace('"Source"', '"Radio 1"').replace('"Load"', '"Radio-1"'))
    output = tmp_path / "schematics"
    result = _run_cli("render", str(spec), "-o", str(output), "--write-wire-ids")
    assert "filename collision" in result.stderr
    assert not list(output.glob("*.svg"))
    assert not spec.with_suffix(".wires.yaml").exists()


def test_failed_render_does_not_write_registry(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    output = tmp_path / "missing-parent" / "schematic.svg"
    result = _run_cli("render", str(spec), "-o", str(output), "--write-wire-ids")

    assert result.returncode == 1
    assert result.stderr.startswith("Error:")
    assert "Traceback" not in result.stderr
    assert not spec.with_suffix(".wires.yaml").exists()


def test_render_matches_persisted_wire_ids(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    first, second = tmp_path / "first.svg", tmp_path / "second.svg"

    written = _run_cli("render", str(spec), "-o", str(first), "--write-wire-ids")
    checked = _run_cli("render", str(spec), "-o", str(second), "--check-wire-ids")

    assert written.returncode == checked.returncode == 0, (written.stderr, checked.stderr)
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.parametrize("alias_kind", ["direct", "symlink", "hardlink"])
def test_report_rejects_output_alias_of_spec(tmp_path, alias_kind):
    spec = _write_bundle_spec(tmp_path)
    before = spec.read_bytes()
    output = spec
    if alias_kind == "symlink":
        output = tmp_path / "alias.json"
        output.symlink_to(spec)
    elif alias_kind == "hardlink":
        output = tmp_path / "alias.json"
        output.hardlink_to(spec)

    result = _run_cli("bom", str(spec), "-o", str(output), "--write-wire-ids")

    assert result.returncode == 1
    assert "overwrite a spec or wire ID sidecar" in result.stderr
    assert spec.read_bytes() == before
    assert not spec.with_suffix(".wires.yaml").exists()


def test_report_rejects_dangling_alias_of_registry(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    sidecar = spec.with_suffix(".wires.yaml")
    output = tmp_path / "alias.json"
    output.symlink_to(sidecar)

    result = _run_cli("bom", str(spec), "-o", str(output))

    assert result.returncode == 1
    assert "overwrite a spec or wire ID sidecar" in result.stderr
    assert not sidecar.exists()


def test_diff_protects_the_second_input_spec(tmp_path):
    before = _write_bundle_spec(tmp_path)
    after = tmp_path / "revision.py"
    original = before.read_bytes()
    after.write_bytes(original)

    result = _run_cli("diff", str(before), str(after), "-o", str(after))

    assert result.returncode == 1
    assert "overwrite a spec or wire ID sidecar" in result.stderr
    assert after.read_bytes() == original


def test_builder_rejects_svg_and_index_collision(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    output = tmp_path / "index.html"

    result = _run_cli("render", str(spec), "-o", str(output), "--builder", "--write-wire-ids")

    assert result.returncode == 1
    assert "filename collision" in result.stderr
    assert not output.exists()
    assert not spec.with_suffix(".wires.yaml").exists()


@pytest.mark.parametrize(("variant", "count"), [("axis", 14), ("g3x", 17)])
def test_aircraft_validates_and_acknowledgments_are_auditable(repo_root, variant, count):
    spec = str(repo_root / "examples" / f"n14ev_{variant}" / "avionics_harness.py")
    result = _run_cli("validate", spec, "--check-wire-ids")
    assert result.returncode == 0, result.stderr
    audit = _run_cli("validate", spec, "--include-acknowledged", "--format", "json")
    assert audit.returncode == 1
    issues = json.loads(audit.stdout)
    assert len(issues) == count
    assert all("acknowledged:" in d["message"] for d in issues)


def test_invalid_spec_cannot_update_registry(tmp_path):
    spec = tmp_path / "test.py"
    spec.write_text(
        'from loome import BusBar, Harness\na,b=BusBar("A"),BusBar("B")\n'
        'a.connect(b,color="invalid")\nharness=Harness("h")'
    )
    result = _run_cli("validate", str(spec), "--write-wire-ids", "--format", "json")
    assert result.returncode == 1
    issue = json.loads(result.stdout)[0]
    assert issue["code"] == "unsupported-wire-color"
    assert issue["source"] == {"path": str(spec), "line": 3}
    text_result = _run_cli("validate", str(spec))
    assert f"[unsupported-wire-color] {spec}:3:" in text_result.stderr
    assert not spec.with_suffix(".wires.yaml").exists()
    spec.write_text("harness = None")
    result = _run_cli("validate", str(spec), "--format", "json")
    assert result.returncode == 1
    assert json.loads(result.stdout)[0]["code"] == "spec-load"


def test_duplicate_wire_fingerprint_reports_connection_in_import(tmp_path):
    spec = tmp_path / "aircraft.py"
    wiring = tmp_path / "wiring.py"
    spec.write_text("from loome import Harness\nfrom wiring import a, b\nharness = Harness('Aircraft')\n")
    wiring.write_text("from loome import BusBar\na, b = BusBar('A'), BusBar('B')\na >> b\na >> b\n")

    result = _run_cli("validate", str(spec), "--format", "json")

    assert result.returncode == 1
    issue = json.loads(result.stdout)[0]
    assert issue["code"] == "wire-identity"
    assert "Duplicate wire fingerprint" in issue["message"]
    assert issue["source"] == {"path": str(wiring), "line": 4}


@pytest.mark.parametrize("content", ["from loome import Harness\nraise RuntimeError('broken')\n", "\nharness = (\n"])
def test_spec_load_errors_report_source_line(tmp_path, content):
    spec = tmp_path / "aircraft.py"
    spec.write_text(content)

    result = _run_cli("validate", str(spec), "--format", "json")
    text_result = _run_cli("validate", str(spec))

    assert result.returncode == 1
    issue = json.loads(result.stdout)[0]
    assert issue["code"] == "spec-load"
    assert issue["source"] == {"path": str(spec), "line": 2}
    assert f"[spec-load] {spec}:2:" in text_result.stderr


def test_missing_disconnect_segment_points_to_declaration(tmp_path):
    spec = tmp_path / "missing.py"
    spec.write_text(
        "from loome import Harness, BusBar, Disconnect\n"
        'a, b, mate = BusBar("A"), BusBar("B"), Disconnect("D")\n'
        "mate.between(a, b)\n"
        'harness = Harness("Missing connection")\n'
    )
    result = _run_cli("validate", str(spec), "--format", "json")
    assert result.returncode == 1
    [issue] = json.loads(result.stdout)
    assert issue["code"] == "wiring-resolution"
    assert issue["source"] == {"path": str(spec.resolve()), "line": 3}


def test_routes_cli_filters_without_writing_ids(tmp_path):
    spec = _write_bundle_spec(tmp_path)
    spec.write_text(spec.read_text().replace("length=12", "length=None"))
    result = _run_cli("routes", str(spec), "--format", "json", "--unresolved")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["summary"] == {"resolved": 2, "total": 4}
    assert len(data["routes"]) == 2
    assert all(row["status"] == "unmeasured" for row in data["routes"])
    assert not spec.with_suffix(".wires.yaml").exists()
    invalid = _run_cli("routes", str(spec), "--run", "INVALID")
    assert invalid.returncode != 0 and "Unknown physical run" in invalid.stderr


def test_routes_text_groups_tasks_and_traces_selected_runs(repo_root):
    spec = str(repo_root / "examples" / "partial_routing.py")
    overview = _run_cli("routes", spec)
    assert overview.returncode == 0, overview.stderr
    assert "Known lengths for 2 of 5 runs · 3 pending" in overview.stdout
    assert overview.stdout.count("Measure from tip to Remote") == 1
    assert "2 runs · FEEDB, DATAB" in overview.stdout
    assert "24 in" in overview.stdout and "26 in" in overview.stdout
    assert "--run FEEDB" in overview.stdout
    trace = _run_cli("routes", spec, "--run", "SENSE")
    assert trace.returncode == 0, trace.stderr
    assert "unmeasured   fork → side" in trace.stdout
    assert "FEEDB" not in trace.stdout
    details = _run_cli("routes", spec, "--unresolved", "--details")
    assert details.returncode == 0, details.stderr
    assert details.stdout.count("in route order") == 3
    assert "FEEDA" not in details.stdout


def test_cli_trunks_and_dimensioned_bundle(repo_root, tmp_path):
    spec = tmp_path / "partial.py"
    spec.write_text((repo_root / "examples/partial_routing.py").read_text())
    result = _run_cli("trunks", str(spec), "--details")
    assert result.returncode == 0, result.stderr
    assert "2 wires · 1 cable" in result.stdout and "FEEDA, SENSE" in result.stdout
    report = tmp_path / "sections.json"
    assert _run_cli("trunks", str(spec), "--format", "json", "-o", str(report)).returncode == 0
    assert json.loads(report.read_text())["sections"][0]["passthrough"] == "Panel opening"
    out = tmp_path / "drawing.svg"
    assert _run_cli("bundle", str(spec), "--name", "Main", "--sections", "-o", str(out)).returncode == 0
    assert "Trunk sections" in out.read_text()
    assert not spec.with_suffix(".wires.yaml").exists()


def test_faces_cli_filters_and_protects_input(repo_root, tmp_path):
    spec = tmp_path / "faces.py"
    spec.write_text((repo_root / "examples/connector_faces.py").read_text())
    out = tmp_path / "faces.svg"
    result = _run_cli("faces", str(spec), "--name", "D1", "-o", str(out))
    assert result.returncode == 0, result.stderr
    assert "Panel plug" in out.read_text() and "Equipment" not in out.read_text()
    report = json.loads(_run_cli("faces", str(spec), "--format", "json", "--name", "Remote.J1").stdout)
    assert report["key"] == "up" and len(report["faces"]) == 1
    assert _run_cli("faces", str(spec), "--name", "unknown").returncode != 0
    assert _run_cli("faces", str(spec), "-o", str(spec)).returncode != 0
    assert not spec.with_suffix(".wires.yaml").exists()


def test_workshop_reports(repo_root, tmp_path):
    spec = tmp_path / "demo.py"
    source = (repo_root / "examples/connector_faces.py").read_text()
    spec.write_text(source)
    result = _run_cli("labels", str(spec), "--format", "rhino", "--run", "OUTA", "--run", "OUTB")
    assert result.returncode == 0, result.stderr
    assert "Manual entries 1" in result.stdout and "character 4" in result.stdout
    result = _run_cli("checks", str(spec), "--format", "json", "--kind", "continuity", "--bundle", "Panel")
    assert len(json.loads(result.stdout)["checks"]) == 3
    result = _run_cli("worksheet", str(spec), "-o", str(spec))
    assert result.returncode != 0 and spec.read_text() == source
    assert not spec.with_suffix(".wires.yaml").exists()
