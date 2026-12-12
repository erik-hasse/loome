from __future__ import annotations

import argparse
import sys

# Keep the existing helper import available to callers.
from loome._internal.commands import (
    _load_harness,  # noqa: F401
    run_command,
)
from loome.wire_ids import WireIdCheckError


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="loome",
        description="Wiring harness diagram generator",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    render_cmd = sub.add_parser("render", help="Render a harness spec to SVG")
    render_cmd.add_argument("spec", help="Python harness spec file")
    render_cmd.add_argument("-o", "--output", default="out.svg", help="Output SVG path")
    render_cmd.add_argument("--no-color", action="store_true", help="Render wires in monochrome")
    render_cmd.add_argument("--builder", action="store_true", help="Emit builder-mode SVG controls and metadata")
    render_cmd.add_argument(
        "--show-unconnected",
        action="store_true",
        help="Render pins with no connections (useful while building the harness)",
    )
    _add_wire_id_args(render_cmd)

    bundle_cmd = sub.add_parser("bundle", help="Render a bundle's physical-layout tree SVG")
    bundle_cmd.add_argument("spec", help="Python harness spec file")
    bundle_cmd.add_argument("-o", "--output", default="bundle.svg", help="Output SVG path")
    bundle_cmd.add_argument("--name", default=None, help="Render only the bundle with this name")
    bundle_cmd.add_argument("--sections", action="store_true", help="Include a dimensioned trunk schedule")
    _add_wire_id_args(bundle_cmd)

    bom_cmd = sub.add_parser("bom", help="Emit a bill of materials (wires, connectors, terminals)")
    bom_cmd.add_argument("spec", help="Python harness spec file")
    bom_cmd.add_argument("-o", "--output", default=None, help="Output file (default: stdout)")
    bom_cmd.add_argument("--format", choices=("md", "csv", "json"), default="md", help="Output format")
    _add_wire_id_args(bom_cmd)

    fuses_cmd = sub.add_parser("fuses", help="Emit the fuse / CB schedule")
    fuses_cmd.add_argument("spec", help="Python harness spec file")
    fuses_cmd.add_argument("-o", "--output", default=None, help="Output file (default: stdout)")
    fuses_cmd.add_argument("--format", choices=("md", "csv", "json"), default="md", help="Output format")
    _add_wire_id_args(fuses_cmd)

    for name, help_text in (
        ("terminations", "Export a pin-by-pin termination schedule"),
        ("cut-list", "Export physical runs and labels"),
        ("netlist", "Export the electrical graph as JSON"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("spec")
        command.add_argument("-o", "--output")
        if name != "netlist":
            command.add_argument("--format", choices=("csv", "json"), default="csv")
        _add_wire_id_args(command)

    routes = sub.add_parser("routes", help="Show routing coverage and missing measurements")
    routes.add_argument("spec")
    routes.add_argument("-o", "--output")
    routes.add_argument("--format", choices=("text", "csv", "json"), default="text")
    routes.add_argument("--unresolved", action="store_true", help="List only runs without a routed length")
    routes.add_argument("--details", action="store_true", help="Trace every selected path in the text report")
    routes.add_argument("--run", help="Inspect a physical run by tracking ID, including any side suffix")
    _add_wire_id_args(routes)

    trunks = sub.add_parser("trunks", help="Count wires and cables crossing each bundle section")
    trunks.add_argument("spec")
    trunks.add_argument("-o", "--output")
    trunks.add_argument("--format", choices=("text", "csv", "json"), default="text")
    trunks.add_argument("--details", action="store_true", help="List tracking IDs under each section in text")
    _add_wire_id_args(trunks)

    faces = sub.add_parser("faces", help="Draw declared connector faces and cavity schedules")
    faces.add_argument("spec")
    faces.add_argument("-o", "--output", help="Write to a file instead of stdout")
    faces.add_argument("--name", help="Select a disconnect ID or component label and connector slot, e.g. Box.J1")
    faces.add_argument("--format", choices=("svg", "json"), default="svg")
    _add_wire_id_args(faces)

    for name, description in (
        ("worksheet", "Build a printable, offline fabrication worksheet"),
        ("checks", "Export continuity, isolation and manual review records"),
        ("labels", "Prepare printable wire labels or a Rhino 4200 entry plan"),
    ):
        command = sub.add_parser(name, help=description)
        command.add_argument("spec")
        command.add_argument("-o", "--output")
        command.add_argument("--bundle", help="Only runs with a path in this bundle")
        command.add_argument(
            "--run", dest="runs", action="append", default=[], help="Exact tracking ID, repeat to select more"
        )
        if name == "worksheet":
            command.add_argument(
                "--isolation", action="store_true", help="Include distinct-net pairs at equipment connectors"
            )
        elif name == "checks":
            command.add_argument("--format", choices=("csv", "json"), default="csv")
            command.add_argument("--kind", choices=("continuity", "isolation", "review"))
        else:
            command.add_argument("--format", choices=("csv", "json", "html", "rhino"), default="csv")
            command.add_argument("--copies", type=int, default=2, help="Copies per marking (default 2)")
            command.add_argument("--width-mm", type=float, default=35, help="HTML label width in mm")
            command.add_argument("--height-mm", type=float, default=9, help="HTML label height in mm")
        _add_wire_id_args(command)

    diff = sub.add_parser("diff", help="Compare two harness revisions as JSON")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument("-o", "--output")

    validate_cmd = sub.add_parser("validate", help="Check wiring and bundle topology")
    validate_cmd.add_argument("--format", choices=("text", "json"), default="text")
    validate_cmd.add_argument(
        "--include-acknowledged", action="store_true", help="Report acknowledged CAN gaps with reasons"
    )
    validate_cmd.add_argument("spec", help="Python harness spec file")
    _add_wire_id_args(validate_cmd)

    args = parser.parse_args()

    try:
        result = run_command(args, stdout=sys.stdout)
    except (ValueError, WireIdCheckError, OSError) as exc:
        raise SystemExit(f"Error: {exc}") from exc

    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.status:
        raise SystemExit(result.status)


def _add_wire_id_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write-wire-ids", action="store_true", help="Update <spec>.wires.yaml with generated wire IDs")
    group.add_argument("--check-wire-ids", action="store_true", help="Fail if generated wire IDs would change sidecar")


if __name__ == "__main__":
    main()
