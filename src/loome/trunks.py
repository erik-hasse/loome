"""Physical occupancy of the sections between bundle breakouts."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import asdict, dataclass, fields
from math import hypot, sqrt
from textwrap import wrap
from typing import TYPE_CHECKING

from .exports import _render_json
from .fabrication import CableRun
from .wire_ids import assign_wire_ids

if TYPE_CHECKING:
    from .bundles import BundleSizing
    from .fabrication import RunIdentity
    from .harness import Harness


@dataclass(frozen=True)
class TrunkSection:
    bundle: str
    start: str
    end: str
    length: float | None
    passthrough: str | None
    wires: tuple[str, ...]
    cables: tuple[str, ...]
    unmarked: tuple[str, ...]
    estimated_diameter_mm: float | None
    missing_diameters: tuple[str, ...]


@dataclass(frozen=True)
class TrunkReport:
    sections: tuple[TrunkSection, ...]
    same_breakout: tuple[str, ...]
    unrouted: tuple[str, ...]
    packing_fraction: float | None


def _size(
    sizing: BundleSizing | None, labels: list[str], identities: dict[str, RunIdentity]
) -> tuple[float | None, tuple[str, ...]]:
    if sizing is None or not labels:
        return None, ()
    diameters = []
    missing = []
    values = sizing.diameters_mm
    for label in labels:
        diameter = values.get(label, values.get(identities[label].base_id))
        if diameter is None:
            missing.append(label)
        else:
            diameters.append(diameter)
    if missing:
        return None, tuple(missing)
    if len(diameters) == 1:
        return diameters[0], ()
    return hypot(*diameters) / sqrt(sizing.packing_fraction), ()


def build_trunks(harness: Harness) -> TrunkReport:
    """Count each physical run along its ordered path, even before measuring it."""
    assignment = harness._wire_id_assignment or assign_wire_ids(harness, None)
    plan = assignment.plan
    runs = dict(plan.runs())
    sizing = harness.bundle_sizing
    sections = []
    unrouted = []
    same_breakout = []
    crossings = defaultdict(list)
    for label, route in plan.routes.items():
        if not route.breakouts:
            unrouted.append(label)
        elif len(route.breakouts) == 1:
            same_breakout.append(label)
        for start, end in zip(route.breakouts, route.breakouts[1:]):
            crossings[route.from_bundle, frozenset((start, end))].append(label)

    seen = set()
    for bundle in harness.bundles:
        if bundle.name in seen:
            raise ValueError(f"Trunk report requires unique bundle names, duplicate {bundle.name!r}")
        seen.add(bundle.name)
        names = set()
        for child in bundle.breakouts:
            if child.id in names:
                raise ValueError(f"Duplicate breakout {child.id!r} in bundle {bundle.name!r}")
            names.add(child.id)
            if child.parent is None:
                continue
            parent = child.parent.id
            labels = sorted(crossings[bundle.name, frozenset((parent, child.id))])
            diameter, missing = _size(sizing, labels, plan.identities)
            sections.append(
                TrunkSection(
                    bundle.name,
                    parent,
                    child.id,
                    child.length_from_parent,
                    child.passthrough,
                    tuple(label for label in labels if not isinstance(runs[label], CableRun)),
                    tuple(label for label in labels if isinstance(runs[label], CableRun)),
                    tuple(label for label in labels if not getattr(runs[label], "marked", True)),
                    diameter,
                    missing,
                )
            )
    return TrunkReport(
        tuple(sections),
        tuple(sorted(same_breakout)),
        tuple(sorted(unrouted)),
        sizing.packing_fraction if sizing else None,
    )


def _section_row(section: TrunkSection) -> dict:
    return {**asdict(section), "wire_count": len(section.wires), "cable_count": len(section.cables)}


def render_trunks(harness: Harness, format: str = "text", *, details: bool = False) -> str:
    report = build_trunks(harness)
    if format == "json":
        return _render_json(
            harness,
            sections=[_section_row(s) for s in report.sections],
            same_breakout=report.same_breakout,
            unrouted=report.unrouted,
            packing_fraction=report.packing_fraction,
        )
    if format == "csv":
        output = io.StringIO(newline="")
        columns = [f.name for f in fields(TrunkSection)]
        columns.extend(["wire_count", "cable_count", "length_unit", "packing_fraction", "unrouted_count"])
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for section in report.sections:
            row = _section_row(section)
            writer.writerow(
                {
                    **{k: ", ".join(v) if isinstance(v, tuple) else v for k, v in row.items()},
                    "length_unit": harness.length_unit,
                    "packing_fraction": report.packing_fraction,
                    "unrouted_count": len(report.unrouted),
                }
            )
        return output.getvalue()
    if format != "text":
        raise ValueError(f"Unknown trunks format {format!r}")
    return _text(harness, report, details)


def _text(harness: Harness, report: TrunkReport, details: bool) -> str:
    lines = [f"{harness.name} · Trunk occupancy", "Each cable counts once, including its conductors and drain."]
    if report.unrouted:
        count = len(report.unrouted)
        noun = "run" if count == 1 else "runs"
        lines.append(f"Incomplete counts · {count} {noun} without a path. See routes --unresolved.")
    if not report.sections:
        lines.append("No trunk sections. Connect two breakouts with after= to define a section.")
    if report.packing_fraction is not None:
        lines.append(f"Diameter estimates use {report.packing_fraction:.1%} area packing for multiple runs.")
    bundle = None
    for section in report.sections:
        if section.bundle != bundle:
            bundle = section.bundle
            lines.append(f"\nBundle {bundle}")
        length = harness.format_length(section.length) if section.length is not None else "unmeasured"
        title = f"  {section.start} → {section.end}   {length}"
        if section.passthrough:
            title += f"   via {section.passthrough}"
        lines.append(title)
        counts = []
        for kind, ids in (("wire", section.wires), ("cable", section.cables)):
            counts.append(f"{len(ids)} {kind}{'' if len(ids) == 1 else 's'}")
        if section.estimated_diameter_mm is not None:
            counts.append(f"estimated diameter {section.estimated_diameter_mm:.2f} mm")
        lines.append("    " + " · ".join(counts))
        if section.missing_diameters:
            lines.append("    Missing outside diameters (mm) for " + ", ".join(section.missing_diameters))
        if details:
            for kind, ids in (("Wires", section.wires), ("Cables", section.cables)):
                if ids:
                    names = (label + (" (unmarked)" if label in section.unmarked else "") for label in ids)
                    lines.extend(
                        wrap(
                            ", ".join(names),
                            initial_indent=f"    {kind}   ",
                            subsequent_indent="      ",
                            width=88,
                            break_long_words=False,
                            break_on_hyphens=False,
                        )
                    )
    if report.same_breakout:
        lines.append(f"\nAt a single breakout · {len(report.same_breakout)} runs cross no trunk section.")
        if details:
            lines.extend(
                wrap(
                    "Tracking IDs   " + ", ".join(report.same_breakout),
                    width=88,
                    initial_indent="  ",
                    subsequent_indent="    ",
                )
            )
    if not details and report.sections:
        lines.append("\nAdd --details to see tracking IDs by section.")
    return "\n".join(lines) + "\n"
