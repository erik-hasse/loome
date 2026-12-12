"""Select fabrication work by physical run, including unmeasured routes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._internal.endpoints import endpoint_label
from .exports import _cut_rows
from .model import CircuitBreaker, Fuse, SupplyTerminal
from .wire_ids import assign_wire_ids

if TYPE_CHECKING:
    from .fabrication import FabricationPlan
    from .harness import Harness


@dataclass(frozen=True)
class WorkSelection:
    harness: Harness
    plan: FabricationPlan
    bundle: str | None
    cuts: dict[str, dict]


def select_work(harness: Harness, *, bundle: str | None = None, runs=()) -> WorkSelection:
    plan = (harness._wire_id_assignment or assign_wire_ids(harness, None)).plan
    if bundle is not None and sum(b.name == bundle for b in harness.bundles) != 1:
        raise ValueError(f"Unknown or ambiguous bundle {bundle!r}")
    selected = set(runs)
    cuts = {}
    for row in _cut_rows(plan, harness.cut_unit):
        key = row["id"]
        route = plan.routes[key]
        if bundle is not None and (not route.breakouts or route.from_bundle != bundle):
            continue
        if not selected or key in selected:
            cuts[key] = row
    if missing := selected - cuts.keys():
        raise ValueError("Unknown physical run or outside selected bundle: " + ", ".join(sorted(missing)))
    if not cuts:
        raise ValueError("No physical runs selected. Use routes to check bundle attachments.")
    # Decorate only the bench copy. Keep the installed endpoint labels stable.
    for segment in plan.graph.segments:
        labels = plan.labels_for_segment(segment)
        if not labels:
            continue
        for endpoint, key, side in ((segment.end_a, labels[0], "from"), (segment.end_b, labels[-1], "to")):
            if key in cuts and isinstance(endpoint, (Fuse, CircuitBreaker, SupplyTerminal)):
                if cuts[key][side] == endpoint_label(endpoint):
                    cuts[key][side] = endpoint_label(endpoint, harness)
    return WorkSelection(harness, plan, bundle, cuts)
