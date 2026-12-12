"""Printable labels and conservative serialization batches for standalone labelers."""

from __future__ import annotations

import csv
import io
from html import escape
from math import isfinite
from typing import TYPE_CHECKING

from .exports import _render_json

if TYPE_CHECKING:
    from .workshop import WorkSelection


def _batches(labels: list[str]):
    # Only change one character, in steps of one. Never depend on rollover,
    # inferred padding or printing a value absent from the selected queue.
    pending = set(labels)
    for seed in sorted(labels):
        if seed not in pending:
            continue
        best = [seed]
        pos = None
        for i, char in enumerate(seed):
            alphabet = next(
                (s for s in ("0123456789", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz") if char in s), ""
            )
            if not alphabet:
                continue
            series = [seed]
            for nxt in alphabet[alphabet.index(char) + 1 :]:
                candidate = seed[:i] + nxt + seed[i + 1 :]
                if candidate not in pending:
                    break
                series.append(candidate)
            if len(series) > len(best):
                best, pos = series, i + 1
        pending.difference_update(best)
        yield best, pos


def _rhino(labels, copies):
    batches = list(_batches(labels))
    lines = [
        "Rhino 4200 · Manual entry plan",
        f"Manual entries {len(batches)} · Markings {len(labels)} · "
        f"Copies each {copies} · Labels {len(labels) * copies}",
        "Positions count from the left starting at 1. Check the preview before printing.",
    ]
    for group, pos in batches:
        lines.append(f"\nEnter {group[0]}")
        if pos is not None:
            lines.append(
                f"  FEED SERIAL · character {pos} ({group[0][pos - 1]}) · step 1 · "
                f"{len(group) - 1} increment{'' if len(group) == 2 else 's'}"
            )
            lines.append("  Preview   " + "  ".join(group))
        else:
            lines.append("  Single marking")
    return "\n".join(lines) + "\n"


def _print_sheet(labels, copies, width, height):
    if not all(isfinite(n) and n > 0 for n in (width, height)):
        raise ValueError("Label width and height must be positive and finite")
    # One page per label for continuous stock. No tracking IDs, headers or page numbers.
    tags = []
    for label in labels:
        size = min(height * 0.60, width * 0.88 / len(label) / 0.65)
        tags.extend([f'<div style="font-size:{size:.6g}mm">{escape(label)}</div>'] * copies)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Loome labels</title>
<style>
@page {{size:{width:g}mm {height:g}mm;margin:0}}
body {{margin:0;background:#e2e8f0}}
div {{display:grid;place-items:center;white-space:pre;background:white;font:bold 1em monospace;
width:{width:g}mm;height:{height:g}mm;margin:4mm;break-inside:avoid}}
@media print {{body {{background:white}} div {{margin:0}} div+div {{break-before:page}}}}
</style><body>{"".join(tags)}</body></html>"""


def render_labels(work: WorkSelection, format="csv", *, copies=2, width_mm=35, height_mm=9) -> str:
    if type(copies) is not int or not 1 <= copies <= 99:
        raise ValueError("Choose 1 to 99 copies per marking")
    labels = [row["label"] for row in work.cuts.values() if row["label"]]
    if not labels:
        raise ValueError("No printable markings in this selection")
    if format == "rhino":
        return _rhino(labels, copies)
    if format == "html":
        return _print_sheet(labels, copies, width_mm, height_mm)
    queue = [{"label": label, "copies": copies} for label in labels]
    if format == "json":
        return _render_json(work.harness, labels=queue)
    if format != "csv":
        raise ValueError(f"Unknown labels format {format!r}")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=["label", "copies"])
    writer.writeheader()
    writer.writerows(queue)
    return output.getvalue()
