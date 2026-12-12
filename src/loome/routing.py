"""Routing coverage for physical runs, including partially measured bundles."""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import asdict
from typing import TYPE_CHECKING

from .exports import _render_json
from .wire_ids import assign_wire_ids

if TYPE_CHECKING:
    from .bundles import Route
    from .harness import Harness


def _actions(route: Route) -> list[str]:
    if route.status == "different_bundles":
        return [f"Check path between {route.from_bundle} and {route.to_bundle}"]
    actions = []
    for name, bundle, leg in (
        (route.from_target, route.from_bundle, route.from_leg),
        (route.to_target, route.to_bundle, route.to_leg),
    ):
        if bundle is None:
            actions.append(f"Attach {name}")
        elif leg is None:
            actions.append(f"Measure {name} leg in {bundle}")
    for i, length in enumerate(route.sections):
        if length is None:
            a, b = sorted(route.breakouts[i : i + 2])
            actions.append(f"Measure {route.from_bundle} trunk {a} ↔ {b}")
    return actions


def render_routes(
    harness: Harness, format: str = "text", *, unresolved: bool = False, run_id: str | None = None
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
                "actions": _actions(route),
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
    lines = [f"{harness.name} · {resolved}/{len(rows)} physical runs resolved"]
    tasks = Counter(action for row in selected for action in set(row["actions"]))
    repeated = sorted(
        ((count, task) for task, count in tasks.items() if count > 1), key=lambda item: (-item[0], item[1])
    )
    if repeated:
        lines.append("\nShared tasks by affected run count")
        lines.extend(f"  {count:>3}  {task}" for count, task in repeated)
    for row in selected:
        marking = "" if row["label"] else " (unmarked)"
        lines.append(f"\n{row['id']}{marking}  {row['from']} → {row['to']}")
        if row["breakouts"]:
            path = [row["breakouts"][0]]
            for distance, point in zip(row["sections"], row["breakouts"][1:], strict=True):
                path.extend([harness.format_length(distance), point])
            lines.append(f"  {row['from_bundle']}  " + " → ".join(path))
            legs = [harness.format_length(row[key]) for key in ("from_leg", "to_leg")]
            lines.append(
                f"  Legs {legs[0]} / {legs[1]}   Routed {harness.format_length(row['routed_length'])}"
                f"   Cut {harness.format_length(row['cut_length'], unit=harness.cut_unit)}"
            )
        lines.extend(f"  {task}" for task in row["actions"])
    return "\n".join(lines) + "\n"
