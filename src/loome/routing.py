"""Routing coverage for physical runs, including partially measured bundles."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import asdict
from textwrap import wrap
from typing import TYPE_CHECKING

from .exports import _render_json
from .wire_ids import assign_wire_ids

if TYPE_CHECKING:
    from .bundles import Route
    from .harness import Harness


def _actions(route: Route, *, explain: bool = False) -> list[str]:
    """Use the same missing dimensions for the CLI and the original export strings."""
    if route.status == "different_bundles":
        return [f"Check path between {route.from_bundle} and {route.to_bundle}"]
    actions = []
    for name, bundle, leg, other, index in (
        (route.from_target, route.from_bundle, route.from_leg, route.to_bundle, 0),
        (route.to_target, route.to_bundle, route.to_leg, route.from_bundle, -1),
    ):
        if bundle is None:
            where = f" in {other}" if other else ""
            actions.append(f"Attach {name} to a breakout{where}" if explain else f"Attach {name}")
        elif leg is None:
            if explain and route.breakouts:
                actions.append(f"Measure from {route.breakouts[index]} to {name} in bundle {bundle}")
            else:
                actions.append(f"Measure {name} leg in {bundle}")
    for i, length in enumerate(route.sections):
        if length is None:
            a, b = sorted(route.breakouts[i : i + 2])
            actions.append(
                f"Measure between {a} and {b} in bundle {route.from_bundle}"
                if explain
                else f"Measure {route.from_bundle} trunk {a} ↔ {b}"
            )
    return actions


def render_routes(
    harness: Harness,
    format: str = "text",
    *,
    unresolved: bool = False,
    run_id: str | None = None,
    details: bool = False,
) -> str:
    """Report route geometry separately from the cut policy, using the assigned plan."""
    if harness._wire_id_assignment is None:
        assign_wire_ids(harness, None)
    plan = harness._wire_id_assignment.plan
    if run_id is not None and run_id not in plan.routes:
        raise ValueError(f"Unknown physical run {run_id!r}")
    rows = []
    for label, run in plan.runs():
        if run_id is not None and label != run_id:
            continue
        route = plan.routes[label]
        rows.append(
            {
                "id": label,
                "label": label if getattr(run, "marked", True) else "",
                "from": run.from_label,
                "to": run.to_label,
                **asdict(route),
                "routed_length": route.length,
                "length_unit": harness.length_unit,
                "cut_length": run.length,
                "cut_unit": harness.cut_unit,
                "actions": _actions(route, explain=format == "text"),
            }
        )
    resolved = sum(row["status"] == "resolved" for row in rows)
    summary = {"resolved": resolved, "total": len(rows)}
    selected = [row for row in rows if not unresolved or row["status"] != "resolved"]
    if format == "json":
        return _render_json(harness, summary=summary, routes=selected)
    if format == "csv":
        output = io.StringIO(newline="")
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "id",
                "label",
                "from",
                "to",
                "status",
                "from_target",
                "to_target",
                "from_bundle",
                "to_bundle",
                "from_leg",
                "to_leg",
                "breakouts",
                "sections",
                "routed_length",
                "length_unit",
                "cut_length",
                "cut_unit",
                "actions",
            ],
        )
        writer.writeheader()
        for row in selected:
            writer.writerow(
                {
                    **row,
                    "breakouts": " → ".join(row["breakouts"]),
                    "sections": " | ".join("?" if n is None else str(n) for n in row["sections"]),
                    "actions": " | ".join(row["actions"]),
                }
            )
        return output.getvalue()
    if format != "text":
        raise ValueError(f"Unknown routes format {format!r}")
    return _text_report(harness, selected, summary, run_id, details)


def _run_name(row: dict) -> str:
    return row["id"] if row["label"] else f"{row['id']} (unmarked)"


def _trace(harness: Harness, row: dict) -> list[str]:
    lines = [f"{_run_name(row)}   {row['from']} → {row['to']}"]
    points = row["breakouts"]
    if points:
        lines.append(f"Bundle {row['from_bundle']} · in route order")
        steps = [("Start leg", row["from"], points[0], row["from_leg"])]
        steps.extend(("Trunk", a, b, n) for a, b, n in zip(points[:-1], points[1:], row["sections"], strict=True))
        steps.append(("End leg", points[-1], row["to"], row["to_leg"]))
        for part, start, end, length in steps:
            dimension = "unmeasured" if length is None else harness.format_length(length)
            lines.append(f"  {part:<10} {dimension:>10}   {start} → {end}")
    if row["routed_length"] is None:
        lines.append("\nRouted and cut lengths are pending.")
        lines.extend(f"  • {task}" for task in dict.fromkeys(row["actions"]))
    else:
        lines.append(f"\nRouted length   {harness.format_length(row['routed_length'])}")
        lines.append(
            f"Cut length      {harness.format_length(row['cut_length'], unit=harness.cut_unit)}  (after cut policy)"
        )
    return lines


def _text_report(harness: Harness, rows: list[dict], summary: dict, run_id: str | None, details: bool) -> str:
    if run_id and rows:
        return "\n".join(_trace(harness, rows[0])) + "\n"
    total, resolved = summary["total"], summary["resolved"]
    lines = [f"{harness.name} · Routing coverage"]
    if not total:
        return lines[0] + "\nNo physical runs in this harness.\n"
    lines.append(f"Known lengths for {resolved} of {total} runs · {total - resolved} pending")
    if not rows:
        lines.append("No unresolved runs match the filter.")
        return "\n".join(lines) + "\n"

    if details:
        for row in rows:
            lines.extend(["", *_trace(harness, row)])
        return "\n".join(lines) + "\n"

    pending = [row for row in rows if row["routed_length"] is None]
    measured = [row for row in rows if row["routed_length"] is not None]
    if pending:
        tasks = defaultdict(list)
        for row in pending:
            for task in dict.fromkeys(row["actions"]):
                tasks[task].append(_run_name(row))
        lines.append("\nWhat to do next")
        if not harness.bundles:
            lines.append("  Define a bundle and its breakouts first. Then attach the endpoints below.")
        for task, affected in sorted(tasks.items(), key=lambda pair: -len(pair[1])):
            count = len(affected)
            noun = "run" if count == 1 else "runs"
            lines.append(f"  {task}")
            lines.extend(
                wrap(
                    ", ".join(affected),
                    width=88,
                    initial_indent=f"    {count} {noun} · ",
                    subsequent_indent="      ",
                    break_long_words=False,
                    break_on_hyphens=False,
                )
            )
        if sum(map(len, tasks.values())) > len(pending):
            lines.append("  A run can need more than one step.")
    if measured:
        lines.append("\nKnown lengths · Cut includes any allowances and rounding")
        width = max(6, *(len(_run_name(row)) for row in measured))
        lines.append(f"  {'Run ID':<{width}}  {'Routed':>10}  {'Cut':>10}   From → To")
        for row in measured:
            route = harness.format_length(row["routed_length"])
            cut = harness.format_length(row["cut_length"], unit=harness.cut_unit)
            lines.append(f"  {_run_name(row):<{width}}  {route:>10}  {cut:>10}   {row['from']} → {row['to']}")
    example = (pending or measured)[0]["id"]
    lines.append(f"\nTrace a single run with --run {example} or show every path with --details.")
    return "\n".join(lines) + "\n"
