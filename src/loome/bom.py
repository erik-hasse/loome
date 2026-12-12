"""Bill-of-materials and fuse-schedule generation.

Pure-data collectors + text renderers (markdown, CSV). No SVG dependency.

The fuse schedule walks out from each `Fuse` / `CircuitBreaker` through splices
and bus bars to identify the protected loads. The BoM is a straight inventory
of wires (with synthetic IDs for unnamed segments), connectors, and terminals.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from natsort import natsort_keygen

from ._internal.endpoints import other_endpoint
from ._internal.endpoints import pin_label as _pin_label
from ._internal.endpoints import pin_owner_label as _class_owner_label
from ._internal.endpoints import terminal_load_kind as _terminal_kind
from .fabrication import (
    CableRun as BomShieldedRow,
)
from .fabrication import (
    DisconnectEntry,
    DisconnectPinRow,  # noqa: F401
    plan_fabrication,
)
from .fabrication import (
    WireRun as BomWireRow,
)
from .model import (
    BusBar,
    CircuitBreaker,
    Fuse,
    Pin,
    SpliceNode,
    Terminal,
    WireSegment,
)

if TYPE_CHECKING:
    from .harness import Harness, ResolvedGraph


_natsort_key = natsort_keygen()

LoadKind = Literal["pin", "busbar", "ground", "offpage", "terminal"]


# ── data ────────────────────────────────────────────────────────────────────


@dataclass
class LoadEndpoint:
    kind: LoadKind
    label: str


@dataclass
class FuseScheduleEntry:
    device: Fuse | CircuitBreaker
    location: str
    wire: WireSegment | None
    wire_length: float | None
    loads: list[LoadEndpoint] = field(default_factory=list)


@dataclass
class GaugeTotals:
    count: int
    total_length: float
    unresolved: int


@dataclass
class SystemTotals:
    wires: int = 0
    cables: int = 0
    conductors: int = 0
    total_length: float = 0.0
    unresolved: int = 0


@dataclass
class Bom:
    wires: list[BomWireRow]
    gauge_totals: dict[str, GaugeTotals]
    connectors: list[tuple[str, str, int]]
    terminals_by_type: dict[str, list[str]]
    disconnects: list[DisconnectEntry] = field(default_factory=list)
    shielded_cables: list[BomShieldedRow] = field(default_factory=list)
    system_totals: dict[str, SystemTotals] = field(default_factory=dict)


def _expand_pin_load(pin: Pin, graph: ResolvedGraph) -> list[LoadEndpoint]:
    if pin._component is not None:
        return [LoadEndpoint(kind="pin", label=_pin_label(pin))]
    matches = graph.instances_for(pin)
    if matches:
        return [LoadEndpoint(kind="pin", label=_pin_label(instance)) for instance in matches]
    # Fall back to the class-level description.
    conn_name = pin._connector_class._connector_name if pin._connector_class is not None else ""
    sig = pin.signal_name or f"pin {pin.number}"
    owner = _class_owner_label(pin)
    label = f"[class] {owner}.{conn_name}.{sig}" if conn_name else f"[class] {owner}.{sig}"
    return [LoadEndpoint(kind="pin", label=label)]


# ── traversal ──────────────────────────────────────────────────────────────


def trace_loads(
    start: Fuse | CircuitBreaker,
    harness: "Harness",
    index: dict[int, list[WireSegment]] | None = None,
    *,
    graph: ResolvedGraph | None = None,
) -> tuple[WireSegment | None, list[LoadEndpoint]]:
    """Walk from a fuse/CB to all loads it protects.

    Returns ``(first_wire, loads)``. Splice nodes fan out transparently; bus
    bars fan out *and* are recorded as a load themselves.
    """
    graph = graph or harness.resolve()
    idx = index if index is not None else graph.adjacency
    visited: set[int] = {id(start)}
    loads: list[LoadEndpoint] = []
    first_wire: WireSegment | None = None
    stack: list[tuple[WireSegment, object]] = [(s, start) for s in idx.get(id(start), [])]

    while stack:
        seg, came_from = stack.pop()
        if first_wire is None:
            first_wire = seg
        other = other_endpoint(seg, came_from)
        if id(other) in visited:
            continue
        visited.add(id(other))

        if isinstance(other, Pin):
            loads.extend(_expand_pin_load(other, graph))
        elif isinstance(other, SpliceNode):
            for s in idx.get(id(other), []):
                if s is not seg:
                    stack.append((s, other))
        elif isinstance(other, BusBar):
            loads.append(LoadEndpoint(kind="busbar", label=other.display_name()))
            for s in idx.get(id(other), []):
                if s is not seg:
                    stack.append((s, other))
        elif isinstance(other, Terminal):
            loads.append(LoadEndpoint(kind=_terminal_kind(other), label=other.display_name()))

    return first_wire, loads


# ── collectors ─────────────────────────────────────────────────────────────


def build_fuse_schedule(harness: "Harness") -> list[FuseScheduleEntry]:
    graph = harness.resolve()
    entries: list[FuseScheduleEntry] = []
    for device in [*harness.fuses, *harness.circuit_breakers]:
        wire, loads = trace_loads(device, harness, graph=graph)
        length = harness.resolved_length(wire) if wire is not None else None
        entries.append(
            FuseScheduleEntry(
                device=device,
                location=harness.location_for(device),
                wire=wire,
                wire_length=length,
                loads=loads,
            )
        )
    return entries


def _gauge_sort_key(g) -> int:
    try:
        return -int(g)
    except (TypeError, ValueError):
        return 0


def build_bom(harness: "Harness") -> Bom:
    plan = plan_fabrication(harness)
    wires, shielded_cables, disconnects = plan.wires, plan.cables, plan.disconnects
    gauge_totals: dict[str, GaugeTotals] = {}
    for wire in wires:
        totals = gauge_totals.setdefault(str(wire.gauge), GaugeTotals(0, 0.0, 0))
        totals.count += 1
        if wire.length is None:
            totals.unresolved += 1
        else:
            totals.total_length += wire.length
    wires.sort(key=lambda r: (_gauge_sort_key(r.gauge), r.color, _natsort_key(r.wire_id)))

    system_totals: dict[str, SystemTotals] = {}
    for w in wires:
        s = system_totals.setdefault(w.system or "—", SystemTotals())
        s.wires += 1
        s.conductors += 1
        if w.length is None:
            s.unresolved += 1
        else:
            s.total_length += w.length
    for c in shielded_cables:
        s = system_totals.setdefault(c.system or "—", SystemTotals())
        s.cables += 1
        s.conductors += c.conductors
        if c.length is None:
            s.unresolved += 1
        else:
            s.total_length += c.length

    connectors: list[tuple[str, str, int]] = []
    for comp in harness.components:
        for conn_name, conn in comp._connectors.items():
            connectors.append((comp.label, conn_name, len(getattr(conn, "_pins", {}))))

    terminals_by_type: dict[str, list[str]] = {}
    for t in harness.terminals:
        terminals_by_type.setdefault(type(t).__name__, []).append(t.id)

    return Bom(
        wires=wires,
        gauge_totals=gauge_totals,
        connectors=connectors,
        terminals_by_type=terminals_by_type,
        disconnects=disconnects,
        shielded_cables=shielded_cables,
        system_totals=system_totals,
    )


# ── markdown rendering ─────────────────────────────────────────────────────


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]

    def _fmt(cells: list[str]) -> str:
        return "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths)) + " |"

    lines = [_fmt(headers), "|" + "|".join("-" * (w + 2) for w in widths) + "|"]
    for row in rows:
        lines.append(_fmt(row))
    return "\n".join(lines)


def _feed_label(loads: list[LoadEndpoint]) -> str:
    if not loads:
        return "—"
    return "; ".join(ld.label for ld in loads)


def render_fuse_schedule_md(entries: list[FuseScheduleEntry], harness: "Harness") -> str:
    headers = ["Type", "ID", "Name", "Amps", "Location", "Wire", "Length", "Feeds"]
    rows = [
        [
            "CB" if isinstance(e.device, CircuitBreaker) else "F",
            e.device.id,
            e.device.name or "",
            str(e.device.amps),
            e.location or "—",
            e.wire.label if e.wire is not None else "—",
            harness.format_length(e.wire_length),
            _feed_label(e.loads),
        ]
        for e in entries
    ]
    title = f"# Fuse / CB Schedule — {harness.name}\n"
    if not rows:
        return f"{title}\n_(no fuses or circuit breakers)_\n"
    return f"{title}\n{_md_table(headers, rows)}\n"


def _shield_label(r: BomShieldedRow) -> str:
    shield = "foil+drain" if r.has_drain else "foil"
    return shield if r.marked else f"{shield} (unlabeled)"


def _bom_combined_rows(bom: Bom, harness: "Harness") -> list[list[str]]:
    rows: list[tuple[str, str, list[str]]] = []
    for r in bom.wires:
        rows.append(
            (
                r.system or "",
                r.wire_id,
                [
                    r.wire_id,
                    "1",
                    str(r.gauge),
                    r.color or "",
                    harness.format_length(r.length, unit=harness.cut_unit),
                    "",
                    r.from_label,
                    r.to_label,
                ],
            )
        )
    for r in bom.shielded_cables:
        rows.append(
            (
                r.system or "",
                r.cable_id,
                [
                    r.cable_id,
                    str(r.conductors),
                    str(r.gauge),
                    r.color or "",
                    harness.format_length(r.length, unit=harness.cut_unit),
                    _shield_label(r),
                    r.from_label,
                    r.to_label,
                ],
            )
        )
    rows.sort(key=lambda t: (t[0], _natsort_key(t[1])))
    return [r[2] for r in rows]


_COMBINED_HEADERS = ["ID", "Cond.", "Gauge", "Color", "Length", "Shield", "From", "To"]


def _bom_gauge_rows(bom: Bom, harness: "Harness") -> list[list[str]]:
    return [
        [
            g,
            str(t.count),
            harness.format_length(t.total_length if t.count > t.unresolved else None, unit=harness.cut_unit),
            str(t.unresolved),
        ]
        for g, t in sorted(bom.gauge_totals.items(), key=lambda kv: _gauge_sort_key(kv[0]))
    ]


def _bom_system_rows(bom: Bom, harness: "Harness") -> list[list[str]]:
    rows = []
    for sys_code, t in sorted(bom.system_totals.items()):
        items = t.wires + t.cables
        length = harness.format_length(t.total_length, unit=harness.cut_unit) if t.unresolved < items else "—"
        rows.append([sys_code, str(t.wires), str(t.cables), str(t.conductors), length, str(t.unresolved)])
    return rows


def _bom_summary_rows(bom: Bom, harness: "Harness") -> list[list[str]]:
    total_wires = len(bom.wires)
    total_cables = len(bom.shielded_cables)
    total_conductors = total_wires + sum(c.conductors for c in bom.shielded_cables)
    total_pins = sum(p for _, _, p in bom.connectors)
    total_terminals = sum(len(ids) for ids in bom.terminals_by_type.values())
    return [
        ["Components", str(len(harness.components))],
        ["Connectors", str(len(bom.connectors))],
        ["Connector pins", str(total_pins)],
        ["Wires", str(total_wires)],
        ["Shielded cables", str(total_cables)],
        ["Total conductors", str(total_conductors)],
        ["Terminals", str(total_terminals)],
        ["Disconnects", str(len(bom.disconnects))],
        ["Systems", str(len(bom.system_totals))],
    ]


def _bom_connector_rows(bom: Bom) -> list[list[str]]:
    return [[c, n, str(p)] for c, n, p in bom.connectors]


def _bom_terminal_rows(bom: Bom) -> list[list[str]]:
    return [[t, str(len(ids)), ", ".join(ids)] for t, ids in sorted(bom.terminals_by_type.items())]


def _bom_disconnect_pin_rows(entry: DisconnectEntry) -> list[list[str]]:
    return [[r.pin, r.signal_name, r.wire_id, str(r.gauge), r.color, r.from_label, r.to_label] for r in entry.pins]


def render_bom_md(bom: Bom, harness: "Harness") -> str:
    parts: list[str] = [f"# Bill of Materials — {harness.name}", ""]

    parts += ["## Wires & cables", ""]
    parts.append(_md_table(_COMBINED_HEADERS, _bom_combined_rows(bom, harness)))

    parts += ["", "## Summary", ""]
    parts.append(_md_table(["Metric", "Count"], _bom_summary_rows(bom, harness)))

    if bom.system_totals:
        parts += ["", "## Totals by system", ""]
        parts.append(
            _md_table(
                ["System", "Wires", "Cables", "Conductors", "Total Length", "Unresolved"],
                _bom_system_rows(bom, harness),
            )
        )

    parts += ["", "## Totals by gauge", ""]
    parts.append(_md_table(["Gauge", "Count", "Total Length", "Unresolved"], _bom_gauge_rows(bom, harness)))

    parts += ["", "## Connectors", ""]
    parts.append(_md_table(["Component", "Connector", "Pins"], _bom_connector_rows(bom)))

    parts += ["", "## Terminals", ""]
    parts.append(_md_table(["Type", "Count", "IDs"], _bom_terminal_rows(bom)))

    if bom.disconnects:
        parts += ["", "## Disconnects", ""]
        for entry in bom.disconnects:
            header = f"### {entry.id}"
            if entry.label:
                header += f" — {entry.label}"
            if entry.part_number:
                header += f"  ({entry.part_number})"
            parts += [header, ""]
            parts.append(
                _md_table(
                    ["Pin", "Signal", "Wire ID", "Gauge", "Color", "From", "To"],
                    _bom_disconnect_pin_rows(entry),
                )
            )
            parts.append("")

    return "\n".join(parts) + "\n"


# ── CSV rendering ──────────────────────────────────────────────────────────


def _csv_section(buf: io.StringIO, title: str, headers: list[str], rows: list[list[str]]) -> None:
    if title:
        buf.write(f"# {title}\n")
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)


def render_fuse_schedule_csv(entries: list[FuseScheduleEntry], harness: "Harness") -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Type", "ID", "Name", "Amps", "Location", "Wire", "Length", "Feeds"])
    for e in entries:
        writer.writerow(
            [
                "CB" if isinstance(e.device, CircuitBreaker) else "F",
                e.device.id,
                e.device.name or "",
                e.device.amps,
                e.location or "",
                e.wire.label if e.wire is not None else "",
                harness.format_length(e.wire_length) if e.wire_length is not None else "",
                "; ".join(ld.label for ld in e.loads),
            ]
        )
    return buf.getvalue()


def render_bom_csv(bom: Bom, harness: "Harness") -> str:
    buf = io.StringIO()
    _csv_section(buf, "Wires & cables", _COMBINED_HEADERS, _bom_combined_rows(bom, harness))
    buf.write("\n")
    _csv_section(buf, "Summary", ["Metric", "Count"], _bom_summary_rows(bom, harness))
    if bom.system_totals:
        buf.write("\n")
        _csv_section(
            buf,
            "Totals by system",
            ["System", "Wires", "Cables", "Conductors", "Total Length", "Unresolved"],
            _bom_system_rows(bom, harness),
        )
    buf.write("\n")
    _csv_section(
        buf, "Totals by gauge", ["Gauge", "Count", "Total Length", "Unresolved"], _bom_gauge_rows(bom, harness)
    )
    buf.write("\n")
    _csv_section(buf, "Connectors", ["Component", "Connector", "Pins"], _bom_connector_rows(bom))
    buf.write("\n")
    _csv_section(buf, "Terminals", ["Type", "Count", "IDs"], _bom_terminal_rows(bom))
    for entry in bom.disconnects:
        buf.write("\n")
        title = f"Disconnect {entry.id}"
        if entry.label:
            title += f" — {entry.label}"
        if entry.part_number:
            title += f" ({entry.part_number})"
        _csv_section(
            buf,
            title,
            ["Pin", "Signal", "Wire ID", "Gauge", "Color", "From", "To"],
            _bom_disconnect_pin_rows(entry),
        )
    return buf.getvalue()
