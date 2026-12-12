"""Standalone, printable work packet. Only the selected physical runs get work records."""

from __future__ import annotations

import json
from dataclasses import asdict
from hashlib import sha256
from html import escape
from typing import TYPE_CHECKING

from .._internal.endpoints import endpoint_label
from ..checks import build_checks
from ..faces import build_faces
from ..model import SpliceNode, Terminal
from ..terminations import _termination_rows
from ..trunks import build_trunks
from .assets import asset_text
from .faces import render_faces_svg

if TYPE_CHECKING:
    from ..workshop import WorkSelection


def _e(value):
    return escape(str(value))


def _table(headings, rows):
    head = "".join(f"<th>{_e(h)}</th>" for h in headings)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def _row(*values):
    return "<tr>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"


def _tick(name, disabled=False):
    return f'<input type="checkbox" aria-label="{_e(name)}" {"disabled" if disabled else ""}>'


def _cuts(work):
    h = work.harness
    rows = []
    for key, r in work.cuts.items():
        route = work.plan.routes[key]
        pending = r["length"] is None
        length = '<span class="hold">Pending</span>' if pending else _e(h.format_length(r["length"], unit=h.cut_unit))
        path = " → ".join(route.breakouts) if route.breakouts else "No path"
        stock = f"{r['conductors']} core · " if r["kind"] == "cable" else ""
        stock += f"{r['gauge']} AWG · {r['color']}"
        rows.append(
            _row(
                _tick("Cut " + key, pending),
                f"<b>{_e(key)}</b><small>{_e(stock)}</small>",
                f"{_e(r['from'])} → {_e(r['to'])}<small>{_e(path)}</small>",
                _e(h.format_length(route.length)),
                f"<strong>{length}</strong>",
                _e(r["label"]) or "<em>Unmarked</em>",
            )
        )
    return _table(("Cut", "Run / stock", "Endpoints / path", "Routed", "Cut length", "Print marking"), rows)


def _junctions(work):
    rows = []
    for endpoint in (*work.harness.splice_nodes, *work.harness.terminals):
        if not isinstance(endpoint, (SpliceNode, Terminal)):
            continue
        ids = []
        for segment in work.plan.graph.connections_for(endpoint):
            label = work.plan.run_id_at(segment, endpoint)
            if label in work.cuts:
                ids.append(label)
        if ids:
            name = endpoint_label(endpoint, work.harness)
            if name != endpoint.id:
                name += f" ({endpoint.id})"
            rows.append(_row(_tick(name), _e(name), _e(type(endpoint).__name__), _e(", ".join(ids))))
    return _table(("Reviewed", "Endpoint", "Type", "Selected run IDs"), rows) if rows else ""


def _sections(work):
    report = build_trunks(work.harness)
    rows = []
    for s in report.sections:
        ids = [key for key in (*s.wires, *s.cables) if key in work.cuts]
        if ids:
            rows.append(
                _row(
                    _e(s.bundle),
                    _e(f"{s.start} → {s.end}"),
                    _e(s.passthrough or "—"),
                    _e(work.harness.format_length(s.length)) if s.length is not None else "Unmeasured",
                    _e(", ".join(ids)),
                )
            )
    return _table(("Bundle", "Section", "Opening", "Length", "Selected run IDs"), rows) if rows else ""


def _terminations(work):
    rows = []
    connectors = set()
    signals = {}
    for row in _termination_rows(work.harness, plan=work.plan):
        key = row["wire_id"]
        if key not in work.cuts:
            continue
        name = row["component"]
        if row["connector"]:
            name += "." + row["connector"]
            connectors.add(name)
        dest = row["destination"]
        if row["disconnect"] is not None:
            signals[key, row["disconnect"], str(row["disconnect_pin"])] = row["signal"]
            dest = f"{row['disconnect']} · cavity {row['disconnect_pin']}"
        rows.append(
            _row(_tick(f"{key} at {name} {row['pin']}"), _e(name), _e(row["pin"]), _e(row["signal"]), _e(key), _e(dest))
        )
    for key in work.cuts:
        for pin in work.plan.cavities.get(key, ()):
            connectors.add(pin.disconnect)
            name = pin.disconnect + " · " + (pin.half or f"run side {work.plan.identities[key].side}")
            signal = (
                "Shield drain"
                if pin.conductor == "drain"
                else pin.signal or signals.get((key, pin.disconnect, str(pin.pin))) or pin.conductor
            )
            rows.append(
                _row(
                    _tick(f"{key} at {name} {pin.pin}"),
                    _e(name),
                    _e(pin.pin),
                    _e(signal),
                    _e(key),
                    _e(pin.contact or "—"),
                )
            )
    return _table(
        ("Done", "Connector / half", "Pin", "Signal", "Run ID", "Destination / contact"), rows
    ) if rows else "", connectors


def _records(checks, kind):
    rows = []
    for i, c in enumerate(checks, 1):
        if c.kind != kind:
            continue
        control = f"""<select aria-label="Result {i}"><option value="">Pending</option>
        <option>Pass</option><option>Fail</option><option>Review</option><option>N/A</option></select>"""
        rows.append(
            _row(
                f"<b>{_e(', '.join(c.runs))}</b><small>{_e(c.signal)}</small>",
                _e(c.start),
                _e(c.end),
                control,
                f'<input type="text" aria-label="Measurement {i}" placeholder="Value + unit">',
                f'<textarea rows="1" aria-label="Notes {i}" placeholder="Notes"></textarea>',
            )
        )
    if not rows:
        return ""
    return _table(("Run / signal", "From", "To", "Result", "Measured", "Notes"), rows)


def render_worksheet(work: WorkSelection, *, isolation=False) -> str:
    h = work.harness
    checks = build_checks(work, isolation=isolation)
    # Exported results and the HTML controls share this order.
    checks.sort(key=lambda c: ("continuity", "review", "isolation").index(c.kind))
    terms, keys = _terminations(work)
    groups = []

    def section(title, body):
        if body:
            groups.append((title, body))

    section("Cut & mark", _cuts(work))
    section("Bundle sections", _sections(work))
    section("Terminations", terms)
    section("Splices & terminals", _junctions(work))
    section("Continuity", _records(checks, "continuity"))
    section("Manual review", _records(checks, "review"))
    section("Isolation candidates", _records(checks, "isolation"))
    declared = any(d.mating for d in h.disconnects) or any(
        c.face is not None for comp in h.components for c in comp._connectors.values()
    )
    if declared:
        diagrams = []
        for face in build_faces(h):
            if face.connector in keys:
                svg = render_faces_svg([face])
                diagrams.append("<figure>" + svg[svg.index("<svg") :] + "</figure>")
        if diagrams:
            section(
                "Connector reference",
                "<p>Full connector views may include runs outside this selection.</p>" + "".join(diagrams),
            )
    content = "".join(
        f'<section id="s{i}"><h2><span>{i:02}</span> {_e(title)}</h2>{body}</section>'
        for i, (title, body) in enumerate(groups, 1)
    )
    nav = "".join(f'<a href="#s{i}">{_e(title)}</a>' for i, (title, _) in enumerate(groups, 1))
    scope = work.bundle or "Whole harness"
    if len(work.cuts) < len(work.plan.routes):
        scope = (work.bundle + " · " if work.bundle else "") + "Selected runs"
    manifest = {
        "harness": h.name,
        "bundle": scope,
        "cuts": list(work.cuts.values()),
        "checks": [asdict(c) for c in checks],
        "pins": {k: work.plan.disconnect_pins(k) for k in work.cuts},
    }
    metadata = json.dumps(manifest, sort_keys=True).replace("<", r"\u003c")
    digest = sha256((json.dumps(manifest, sort_keys=True) + content).encode()).hexdigest()[:20]
    pending = sum(row["length"] is None for row in work.cuts.values())
    total = len(work.cuts)
    label_count = sum(bool(row["label"]) for row in work.cuts.values())
    warning = f"{pending} pending lengths. Keep those runs on hold until measured." if pending else ""
    note = (
        "Isolation pairs are candidates on distinct modeled nets."
        if isolation
        else "Isolation pairs omitted. Add --isolation to include them."
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(h.name)} · Fabrication worksheet</title><style>{asset_text("worksheet.css")}</style></head>
<body data-plan="{digest}"><header><div><b>LOOME</b> / FABRICATION</div>
<div><button id="save">Export record</button> <button id="load">Import</button>
<input type="file" hidden accept=".json" id="file"> <button id="print">Print / PDF</button></div></header>
<main><div id="notice" role="status"></div>
<div class="eyebrow">{_e(scope)} &nbsp; / &nbsp; PLAN {digest}</div>
<h1>{_e(h.name)}</h1>
<div class="stats"><div><strong>{total}</strong> physical runs</div>
<div><strong>{total - pending}</strong> known lengths</div>
<div><strong>{label_count}</strong> markings</div><div><strong>{len(checks)}</strong> check records</div></div>
<p class="warning">{warning}</p>
<p>Check expectations describe the modeled harness only. Confirm test boundaries and acceptance criteria separately.
{note} Use the marking column for labels. Run IDs are for tracking.</p>
<div class="meta"><label>Builder <input type="text" aria-label="Builder"></label>
<label>Date <input type="text" aria-label="Date"></label><strong id="progress"></strong></div>
<nav>{nav}</nav>{content}</main>
<script type="application/json" id="manifest">{metadata}</script>
<script>{asset_text("worksheet.js")}</script></body></html>
"""
