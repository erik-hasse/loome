"""HTML assembly for the builder command."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from loome.renderers.assets import asset_text
from loome.renderers.builder import builder_entries_for_script, builder_legacy_progress
from loome.renderers.remote_boxes import _pin_row_id


def _safe_filename(label: str) -> str:
    """Convert a component label to a safe SVG filename stem."""
    return re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_") or "component"


def _builder_component_options(entries: list[dict[str, str]]) -> str:
    options: list[str] = []
    for entry in entries:
        target = entry.get("target")
        target_attr = f' data-target="{html.escape(target, quote=True)}"' if target else ""
        options.append(
            f'<option value="{html.escape(entry["stem"], quote=True)}"{target_attr}>'
            f"{html.escape(entry['label'])}</option>"
        )
    return "\n".join(options)


def _builder_component_entries(harness, layout_result) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for comp in harness.components:
        if not comp.render:
            continue
        rect = layout_result.section_rects.get(id(comp))
        if rect is None:
            continue
        entries.append(
            {
                "label": comp.label,
                "stem": _safe_filename(comp.label),
                "target": f"sh-comp-{int(rect.y)}",
            }
        )
    return entries


def _builder_pin_index(layout_result) -> dict[str, str]:
    pages: dict[str, str] = {}
    for row in layout_result.all_rows:
        if row.is_continuation:
            continue
        comp = row.pin._component
        if comp is None:
            continue
        pages[_pin_row_id(row.pin)] = _safe_filename(comp.label)
    return pages


def _builder_shell(
    *,
    builder_key: str,
    pages: list[dict[str, str]],
    harness,
    pin_index: dict[str, str],
    progress_name: str,
    selector_entries: list[dict[str, str]] | None = None,
    single_page: bool = False,
) -> str:
    entries = builder_entries_for_script(harness)
    legacy_progress = builder_legacy_progress(harness, entries)
    entries_json = json.dumps(entries).replace("<", r"\u003c")
    pin_index_json = json.dumps(pin_index)
    component_options = _builder_component_options(selector_entries or pages)
    component_selector = (
        f'<select id="loome-builder-component" aria-label="Component">{component_options}</select>'
        if component_options
        else ""
    )
    views = "\n".join(
        f'<section class="component-view" data-component="{page["stem"]}" hidden>{page["svg"]}</section>'
        for page in pages
    )
    return asset_text("builder.html").format(
        title="Loome Builder",
        css=asset_text("builder.css"),
        component_selector=component_selector,
        views=views,
        builder_key=json.dumps(builder_key),
        entries=entries_json,
        legacy_progress=json.dumps(legacy_progress),
        pin_index=pin_index_json,
        progress_name=json.dumps(progress_name),
        single_page=json.dumps(single_page),
        js=asset_text("builder.js"),
    )


def _read_svg_markup(path: Path) -> str:
    svg_markup = path.read_text(encoding="utf-8")
    svg_markup = re.sub(r"^\s*<\?xml[^>]*>\s*", "", svg_markup)
    return svg_markup


def _write_builder_index(
    output: Path,
    pages: list[dict[str, str]],
    builder_key: str,
    harness,
    pin_index: dict[str, str],
    progress_name: str,
    selector_entries: list[dict[str, str]] | None = None,
    single_page: bool = False,
) -> None:
    output.joinpath("index.html").write_text(
        _builder_shell(
            builder_key=builder_key,
            pages=pages,
            harness=harness,
            pin_index=pin_index,
            progress_name=progress_name,
            selector_entries=selector_entries,
            single_page=single_page,
        ),
        encoding="utf-8",
    )
