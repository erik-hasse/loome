from __future__ import annotations

from dataclasses import dataclass

import drawsvg as draw

from .._internal.endpoints import endpoint_label, is_local_segment
from ..disconnects import DisconnectPin
from ..fabrication import _disconnect_pin_label
from ..harness import Harness
from ..layout.engine import COMPONENT_HEADER_H, MARGIN, LayoutResult
from ..layout.geometry import Rect
from ..model import BusBar, CircuitBreaker, Fuse, GroundSymbol, OffPageReference, Pin, SpliceNode, Terminal, WireSegment
from .builder import run_key_for_segment
from .colors import _effective_color_code, _wire_attrs
from .primitives import _MONO_CHAR_W, _draw_section_bg, _draw_splice_symbol, _draw_terminal
from .wires import _expand_connections

_ROW_HEIGHT = 34
_CONTENT_PAD = 12
_SYMBOL_PAD = 12
_SYMBOL_TYPES = (BusBar, CircuitBreaker, Fuse, GroundSymbol, OffPageReference)
_Endpoint = Terminal | SpliceNode | DisconnectPin


@dataclass(frozen=True)
class _TerminalRun:
    segment: WireSegment
    left: _Endpoint
    right: _Endpoint
    label: str
    run_key: str | None


@dataclass(frozen=True)
class TerminalWiringSection:
    rect: Rect
    runs: list[_TerminalRun]
    left_x: float
    right_x: float

    @property
    def canvas_width(self) -> float:
        return self.rect.x2 + MARGIN

    @property
    def canvas_height(self) -> float:
        return self.rect.y2 + MARGIN


def _visible_splice_legs(layout: LayoutResult) -> set[tuple[int, int]]:
    """Identify the segment and starting endpoint of each drawn splice leg."""
    return {
        (id(outward), id(splice))
        for row in layout.all_rows
        if row.rect.h > 0
        for _, splice, outward in _expand_connections(row.connections, row.pin, row.class_pin, row.active_ids)
        if outward is not None
    }


def _label(endpoint: _Endpoint) -> str:
    return _disconnect_pin_label(endpoint) if isinstance(endpoint, DisconnectPin) else endpoint_label(endpoint)


def plan_terminal_wiring(harness: Harness, layout: LayoutResult, colored: bool) -> TerminalWiringSection | None:
    graph = harness.resolve()
    candidates = [
        seg
        for seg in graph.segments
        if not isinstance(seg.end_a, Pin) and not isinstance(seg.end_b, Pin) and not is_local_segment(seg)
    ]
    if not candidates:
        return None

    visible_legs = _visible_splice_legs(layout)
    assignment = harness._wire_id_assignment
    physical_runs = dict(assignment.plan.runs()) if assignment else {}
    runs: list[_TerminalRun] = []
    for seg in candidates:
        start, end = seg.end_a, seg.end_b
        disconnect = seg.disconnect_pin
        labels = assignment.plan.labels_for_segment(seg) if assignment else ()
        default_marking = seg.wire_id or f"{seg.gauge}{_effective_color_code(seg, {}, colored)}"
        if disconnect is None:
            if (id(seg), id(start)) in visible_legs or (id(seg), id(end)) in visible_legs:
                continue
            sides = [(start, end, start, default_marking)]
        else:
            sides = [
                (start, disconnect, start, default_marking + "A"),
                (disconnect, end, end, default_marking + "B"),
            ]
        for index, (left, right, local, fallback) in enumerate(sides):
            if (id(seg), id(local)) in visible_legs:
                continue
            label = labels[index] if index < len(labels) else fallback
            run = physical_runs.get(label)
            if disconnect is not None:
                length = (harness.resolved_sides(seg) or (None, None))[index]
            else:
                length = harness.resolved_length(seg)
            if (run is not None and not getattr(run, "marked", True)) or (
                seg.shield_group is not None and not seg.shield_group.marked
            ):
                label = "unlabeled"
            runs.append(
                _TerminalRun(
                    seg,
                    left,
                    right,
                    f"{label} / {harness.format_length(length)}",
                    run_key_for_segment(harness, seg, local),
                )
            )

    if not runs:
        return None

    left_width = max(len(_label(run.left)) for run in runs) * _MONO_CHAR_W + _CONTENT_PAD + _SYMBOL_PAD
    right_width = max(len(_label(run.right)) for run in runs) * _MONO_CHAR_W + _CONTENT_PAD + _SYMBOL_PAD
    wire_width = max(150, max(max(len(run.label), len(run.segment.notes)) for run in runs) * _MONO_CHAR_W + 40)
    width = max(layout.canvas_width - 2 * MARGIN, left_width + wire_width + right_width)
    y = layout.canvas_height - MARGIN
    height = COMPONENT_HEADER_H + _ROW_HEIGHT * len(runs) + _CONTENT_PAD
    rect = Rect(MARGIN, y, width, height)
    return TerminalWiringSection(rect, runs, rect.x + left_width, rect.x2 - right_width)


def _draw_endpoint(dwg: draw.Drawing, endpoint: _Endpoint, x: float, y: float, *, left: bool) -> None:
    if isinstance(endpoint, SpliceNode):
        _draw_splice_symbol(dwg, x, y)
    elif isinstance(endpoint, _SYMBOL_TYPES):
        _draw_terminal(dwg, endpoint, x, y)
    else:
        dwg.append(draw.Circle(x, y, 4, fill="white", stroke="#475569", stroke_width=1.5))
    dwg.append(
        draw.Text(
            _label(endpoint),
            9,
            x - _SYMBOL_PAD if left else x + _SYMBOL_PAD,
            y + 3,
            text_anchor="end" if left else "start",
            fill="#1e293b",
            font_family="ui-monospace, monospace",
        )
    )


def draw_terminal_wiring(dwg: draw.Drawing, section: TerminalWiringSection, colored: bool) -> None:
    _draw_section_bg(dwg, section.rect, "Terminal wiring")
    for index, run in enumerate(section.runs):
        y = section.rect.y + COMPONENT_HEADER_H + (index + 0.5) * _ROW_HEIGHT
        wire_attrs = _wire_attrs(run.segment, {}, colored)
        group = draw.Group(data_seg_id=run.run_key, class_="builder-wire") if run.run_key else draw.Group()
        group.append(draw.Line(section.left_x, y, section.right_x, y, **wire_attrs))
        group.append(
            draw.Text(
                run.label,
                9,
                section.left_x + 16,
                y - 4,
                fill="#475569",
                font_family="ui-monospace, monospace",
            )
        )
        if run.segment.notes:
            group.append(
                draw.Text(
                    run.segment.notes,
                    9,
                    section.left_x + 16,
                    y + 11,
                    fill="#475569",
                    font_style="italic",
                    font_family="ui-monospace, monospace",
                )
            )
        dwg.append(group)
        _draw_endpoint(dwg, run.left, section.left_x, y, left=True)
        _draw_endpoint(dwg, run.right, section.right_x, y, left=False)
