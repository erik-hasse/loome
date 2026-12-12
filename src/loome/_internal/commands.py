"""Command execution and output handling for the Loome CLI."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from loome._internal.cli_builder import (
    _builder_component_entries,
    _builder_pin_index,
    _read_svg_markup,
    _safe_filename,
    _write_builder_index,
)
from loome._internal.source import LocatedError
from loome.bom import (
    build_bom,
    build_fuse_schedule,
    render_bom_csv,
    render_bom_md,
    render_fuse_schedule_csv,
    render_fuse_schedule_md,
)
from loome.checks import render_checks
from loome.exports import render_bom_json, render_cut_list, render_fuses_json, render_netlist
from loome.faces import build_faces, render_faces_json
from loome.labels import render_labels
from loome.layout.bundle_layout import layout_bundle
from loome.layout.engine import layout
from loome.renderers.builder import builder_entries_for_script
from loome.renderers.bundle import render_bundle
from loome.renderers.faces import render_faces_svg
from loome.renderers.svg import render
from loome.renderers.worksheet import render_worksheet
from loome.revisions import render_diff
from loome.routing import render_routes
from loome.spec import load_spec
from loome.terminations import render_terminations
from loome.trunks import build_trunks, render_trunks
from loome.validation import Diagnostic, validate
from loome.wire_ids import WireIdCheckError, assign_wire_ids, harness_builder_key
from loome.workshop import select_work

if TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import Sequence
    from typing import TextIO

    from loome.harness import Harness


@dataclass(frozen=True)
class CommandResult:
    stdout: str = ""
    stderr: str = ""
    status: int = 0


def run_command(args: Namespace, *, stdout: TextIO) -> CommandResult:
    """Execute a parsed command, persisting previewed IDs after successful output."""
    if args.cmd == "validate":
        return _validate(args)
    if args.cmd == "diff":
        before, after = Path(args.before).resolve(), Path(args.after).resolve()
        _report_destination(args.output, before, after)
        _emit(render_diff(_load_harness(before), _load_harness(after)), args.output, stdout)
        return CommandResult()

    path = Path(args.spec).resolve()
    harness = _load_harness(path, check_wire_ids=args.check_wire_ids)
    if args.cmd == "render":
        result = _render(args, harness, path)
    elif args.cmd == "bundle":
        result = _bundle(args, harness, path)
    else:
        _report_destination(args.output, path)
        _emit(_report(args, harness), args.output, stdout)
        result = CommandResult()
    if args.write_wire_ids:
        assign_wire_ids(harness, path, persist=True)
    return result


def _load_harness(spec_path: Path, *, persist_wire_ids: bool = False, check_wire_ids: bool = False) -> Harness:
    if not spec_path.exists():
        raise FileNotFoundError(f"spec file not found: {spec_path}")
    harness = load_spec(spec_path)
    assign_wire_ids(harness, spec_path, persist=persist_wire_ids, check=check_wire_ids)
    return harness


def _report_destination(output: str | None, *specs: Path) -> None:
    if output is not None:
        _check_output_paths([Path(output)], specs)


def _check_output_paths(outputs: Sequence[Path], specs: Sequence[Path]) -> None:
    protected = {p for spec in specs for p in (spec, spec.with_suffix(".wires.yaml"))}
    protected_paths = {str(p.resolve()).casefold() for p in protected}
    protected_files = {_file_identity(p) for p in protected} - {None}
    seen_paths: set[str] = set()
    seen_files: set[tuple[int, int]] = set()
    for output in outputs:
        target = output.resolve()
        identity = _file_identity(target)
        key = str(target).casefold()
        if key in protected_paths or identity in protected_files:
            raise ValueError(f"output would overwrite a spec or wire ID sidecar: {output}")
        if key in seen_paths or identity in seen_files:
            raise ValueError(f"output filename collision: {output}")
        if target.is_dir():
            raise IsADirectoryError(f"output is a directory: {output}")
        seen_paths.add(key)
        if identity is not None:
            seen_files.add(identity)


def _file_identity(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino


def _emit(text: str, output: str | None, stdout: TextIO) -> None:
    if output is None:
        stdout.write(text)
        stdout.flush()
    else:
        Path(output).write_text(text)


def _report(args: Namespace, harness: Harness) -> str:
    if args.cmd == "bom":
        renderer = {"md": render_bom_md, "csv": render_bom_csv, "json": render_bom_json}[args.format]
        return renderer(build_bom(harness), harness)
    if args.cmd == "fuses":
        renderer = {"md": render_fuse_schedule_md, "csv": render_fuse_schedule_csv, "json": render_fuses_json}[
            args.format
        ]
        return renderer(build_fuse_schedule(harness), harness)
    if args.cmd in ("labels", "checks", "worksheet"):
        work = select_work(harness, bundle=args.bundle, runs=args.runs)
        if args.cmd == "labels":
            return render_labels(
                work, args.format, copies=args.copies, width_mm=args.width_mm, height_mm=args.height_mm
            )
        if args.cmd == "checks":
            return render_checks(work, args.format, kind=args.kind)
        return render_worksheet(work, isolation=args.isolation)
    if args.cmd == "faces":
        if args.format == "json":
            return render_faces_json(harness, args.name)
        return render_faces_svg(build_faces(harness, args.name))
    if args.cmd == "trunks":
        return render_trunks(harness, args.format, details=args.details)
    if args.cmd == "routes":
        return render_routes(harness, args.format, unresolved=args.unresolved, run_id=args.run, details=args.details)
    if args.cmd == "netlist":
        return render_netlist(harness)
    renderer = {"cut-list": render_cut_list, "terminations": render_terminations}[args.cmd]
    return renderer(harness, args.format)


def _render(args: Namespace, harness: Harness, path: Path) -> CommandResult:
    output = Path(args.output)
    per_component = output.is_dir() or not output.suffix
    components = [component for component in harness.components if component.render] if per_component else [None]
    targets = [output / f"{_safe_filename(c.label)}.svg" if c is not None else output for c in components]
    builder_dir = output if per_component else output.parent
    builder_index = [builder_dir / "index.html"] if args.builder else []
    _check_output_paths(targets + builder_index, [path])

    layout_result = layout(harness, show_unconnected=args.show_unconnected)
    if per_component:
        output.mkdir(parents=True, exist_ok=True)
    pages = []
    for component, target in zip(components, targets, strict=True):
        render(harness, layout_result, target, colored=not args.no_color, component=component, builder=args.builder)
        if args.builder:
            label = target.stem if component is None else component.label
            pages.append({"label": label, "stem": target.stem, "svg": _read_svg_markup(target)})
    if args.builder:
        assignment = harness._wire_id_assignment
        assert assignment is not None
        key = harness_builder_key(harness, assignment.entries, builder_entries_for_script(harness))
        _write_builder_index(
            builder_dir,
            pages,
            key,
            harness,
            _builder_pin_index(layout_result),
            path.with_suffix(".progress.json").name,
            selector_entries=pages if per_component else _builder_component_entries(harness, layout_result),
            single_page=not per_component,
        )
    count = len(components) if per_component else len(harness.components)
    target_display = f"{output}/" if per_component else str(output)
    return CommandResult(stdout=f"Rendered {count} component(s) → {target_display}\n")


def _bundle(args: Namespace, harness: Harness, path: Path) -> CommandResult:
    if not harness.bundles:
        raise ValueError("spec has no bundles to render")
    bundles = [bundle for bundle in harness.bundles if not args.name or bundle.name == args.name]
    if not bundles:
        raise ValueError(f"no bundle named {args.name!r}")

    output = Path(args.output)
    targets = [output]
    if len(bundles) > 1:
        suffix = output.suffix or ".svg"
        targets = [output.parent / f"{output.stem}_{_safe_filename(bundle.name)}{suffix}" for bundle in bundles]
    _check_output_paths(targets, [path])
    warnings = harness.validate_bundles()
    messages = []
    trunks = build_trunks(harness) if args.sections else None
    for bundle, target in zip(bundles, targets, strict=True):
        render_bundle(layout_bundle(bundle, harness, trunks=trunks), harness, target)
        messages.append(f"Rendered bundle {bundle.name!r} → {target}\n")
    return CommandResult(stdout="".join(messages), stderr="".join(f"warning: {warning}\n" for warning in warnings))


def _validate(args: Namespace) -> CommandResult:
    issues = []
    stage = "spec-load"
    try:
        path = Path(args.spec).resolve()
        harness = load_spec(path)
        stage = "wiring-resolution"
        issues = validate(harness, include_acknowledged=args.include_acknowledged)
        stage = "wire-identity"
        if not any(issue.code in ("ambiguous-class-wiring", "connector-face") for issue in issues):
            assign_wire_ids(harness, path, check=args.check_wire_ids, persist=args.write_wire_ids and not issues)
    except (ValueError, WireIdCheckError, OSError) as exc:
        issues.append(Diagnostic(stage, str(exc), "error", exc.source if isinstance(exc, LocatedError) else None))
    if args.format == "json":
        data = [{key: value for key, value in asdict(issue).items() if value is not None} for issue in issues]
        return CommandResult(stdout=f"{json.dumps(data, indent=2)}\n", status=int(bool(issues)))
    if not issues:
        return CommandResult(stdout="OK\n")

    messages = []
    for issue in issues:
        location = f"{issue.source}: " if issue.source else ""
        message = issue.message.removeprefix(f"{issue.source.path}: ") if issue.source else issue.message
        messages.append(f"{issue.severity}: [{issue.code}] {location}{message}\n")
    return CommandResult(stderr="".join(messages), status=1)
