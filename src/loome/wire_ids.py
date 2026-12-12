"""Stable, auto-generated wire IDs persisted in a sidecar YAML.

Wire IDs follow the format ``XXXGGCCNN`` (and ``XXXGGCCNNS`` for the two halves
of a wire crossing a disconnect):

  XXX  1-4 letter system code (from ``System(...)`` context or component default)
  GG   gauge zero-padded to 2 digits
  CC   2-letter color code, padded with ``_`` if the source code is 1 letter,
       or literally ``SH`` for shielded cables
  NN   counter unique within the system, zero-padded to 2 digits
  S    'A' (end_a side) / 'B' (end_b side) suffix on disconnect-split rows

Identity across edits is by canonicalized endpoint *fingerprint*: a sorted,
joined description of the wire's two endpoints (or, for a shielded cable, of
the group's member set). The sidecar (``<spec>.wires.yaml``) records
``fingerprint -> id``; on load we re-fingerprint each segment, look up its ID,
and only mint a new one for segments whose fingerprint isn't already on file.
Entries whose fingerprint no longer matches anything are kept in an ``orphans``
section so a rename can be recovered by hand.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

import yaml

from ._internal.endpoints import is_local_segment as _is_local_segment
from ._internal.endpoints import segment_fingerprint
from ._internal.shields import (
    is_single_oval_pin,
    segment_touches_single_oval_shield,
    segments_for_shield,
)
from ._internal.source import LocatedError, SourceLocation
from ._internal.systems import DEFAULT_SYSTEM
from ._internal.systems import require_system as _require_system
from ._internal.systems import resolve_system as _resolve_system
from .fabrication import FabricationPlan, plan_fabrication
from .model import (
    Pin,
    ShieldGroup,
    WireSegment,
)

if TYPE_CHECKING:
    from .harness import Harness, ResolvedGraph


@dataclass
class _Entry:
    id: str
    fingerprint: str
    system: str
    kind: str  # "segment" or "shield"
    source: SourceLocation | None = None


@dataclass(frozen=True)
class WireIdEntry:
    id: str
    fingerprint: str
    system: str
    kind: str
    run_key: str


@dataclass
class WireIdAssignment:
    entries: list[WireIdEntry]
    orphans: list[WireIdEntry]
    sidecar_path: Path | None
    plan: FabricationPlan
    changed: bool = False


class WireIdCheckError(RuntimeError):
    """Raised when ``check=True`` detects that the sidecar would change."""


# ── fingerprints ────────────────────────────────────────────────────────────


def fingerprint_segment(seg: WireSegment) -> str:
    return segment_fingerprint(seg)


def fingerprint_shield(
    sg: ShieldGroup, members: list[WireSegment], instance_pins: Mapping[int, Pin] | None = None
) -> str:
    label = sg.label.strip() if sg.label else ""
    fingerprints: set[str] = set()
    for member in members:
        fingerprint = segment_fingerprint(member, instance_pins)
        if fingerprint in fingerprints:
            raise LocatedError(f"Duplicate wire fingerprint {fingerprint!r} in shielded cable", source=member._source)
        fingerprints.add(fingerprint)
    member_fps = sorted(fingerprints)
    if any(member.conductor_id is not None for member in members):
        return "shield-conductors:" + json.dumps([label, member_fps], ensure_ascii=False)
    body = "|".join(member_fps)
    if label:
        return f"shield:{label}:{body}"
    return f"shield:{body}"


def _stable_instance_pins(harness: Harness, graph: ResolvedGraph) -> dict[int, Pin]:
    """Use the opting-in instance's identity for uniquely owned class wiring."""
    explicit_ids = {component.stable_id for component in harness.components if component.stable_id is not None}
    if not explicit_ids:
        return {}

    claimed: set[str] = set()
    for component in harness.components:
        key = component.stable_id or component.label
        if key in explicit_ids:
            if key in claimed:
                raise ValueError(f"Duplicate component identity {key!r}")
            claimed.add(key)

    instance_pins = {}
    for component, _, pin, effective in graph.pins:
        if effective is pin or component.stable_id is None:
            continue
        if not any(
            not (_is_local_segment(segment) or segment_touches_single_oval_shield(segment))
            for segment in graph.connections_for(effective)
        ):
            continue
        if len(graph.instances_for(effective)) != 1:
            raise ValueError(
                f"Component {component.label!r} uses stable_id with shared class wiring; "
                "define per-instance wiring for that component"
            )
        instance_pins[id(effective)] = pin
    return instance_pins


# ── system resolution ──────────────────────────────────────────────────────


def _resolve_shield_system(sg: ShieldGroup, members: list[WireSegment], default: str | None) -> str:
    explicit: set[str] = set()
    for s in members:
        sys = _resolve_system(s, None)
        if sys is not None:
            explicit.add(sys)
    if len(explicit) > 1:
        raise ValueError(
            f"Shielded cable {fingerprint_shield(sg, members)} spans multiple systems: {sorted(explicit)}. "
            "Pick one explicitly."
        )
    if explicit:
        return next(iter(explicit))
    if default is None:
        raise ValueError(
            f"Shielded cable {fingerprint_shield(sg, members)} has no system and harness.default_system is None."
        )
    return default


# ── formatting ─────────────────────────────────────────────────────────────


def _format_gauge(gauge) -> str:
    try:
        return f"{int(gauge):02d}"
    except (TypeError, ValueError):
        return str(gauge) if gauge else "00"


# ── sidecar I/O ────────────────────────────────────────────────────────────


def _sidecar_path(spec_path: Path) -> Path:
    return spec_path.with_suffix(".wires.yaml")


def _validate_entries(entries: list[_Entry], source: str) -> None:
    fingerprints: dict[str, _Entry] = {}
    owner_by_id: dict[str, str] = {}
    for entry in entries:
        if entry.fingerprint in fingerprints:
            raise LocatedError(
                f"Duplicate wire fingerprint {entry.fingerprint!r} in {source}",
                source=entry.source or fingerprints[entry.fingerprint].source,
            )
        if entry.id and entry.id in owner_by_id:
            raise LocatedError(
                f"Duplicate wire ID {entry.id!r} in {source}: {owner_by_id[entry.id]!r} and {entry.fingerprint!r}",
                source=entry.source or fingerprints[owner_by_id[entry.id]].source,
            )
        fingerprints[entry.fingerprint] = entry
        if entry.id:
            owner_by_id[entry.id] = entry.fingerprint


def _load_sidecar(data: str, path: Path) -> tuple[list[_Entry], list[_Entry]]:
    try:
        decoded = yaml.safe_load(data) if data.strip() else {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid wire registry {path}: {exc}") from exc
    if not isinstance(decoded, dict) or decoded.get("version", 1) != 1 or (decoded and "wires" not in decoded):
        raise ValueError(f"Invalid or unsupported wire registry {path}")

    def entries(key: str) -> list[_Entry]:
        records = decoded.get(key)
        if records is None:
            return []
        if not isinstance(records, list):
            raise ValueError(f"Invalid {key} list in {path}")
        result = []
        for index, raw in enumerate(records, 1):
            if (
                not isinstance(raw, dict)
                or not all(isinstance(raw.get(field), str) and raw[field].strip() for field in ("id", "fingerprint"))
                or not isinstance(raw.get("system", ""), str)
                or raw.get("kind", "segment") not in ("segment", "shield", "canbus")
            ):
                raise ValueError(f"Invalid {key} entry {index} in {path}")
            result.append(_Entry(raw["id"], raw["fingerprint"], raw.get("system", ""), raw.get("kind", "segment")))
        return result

    wires, orphans = entries("wires"), entries("orphans")
    _validate_entries(wires + orphans, str(path))
    return wires, orphans


def _write_sidecar(path: Path, data: str) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        if path.exists():
            temporary.chmod(S_IMODE(path.stat().st_mode))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _dump_sidecar_text(wires: list[_Entry], orphans: list[_Entry]) -> str:
    def _dump(es: list[_Entry]) -> list[dict]:
        return [{"id": e.id, "fingerprint": e.fingerprint, "system": e.system, "kind": e.kind} for e in es]

    data = {
        "version": 1,
        "wires": _dump(sorted(wires, key=lambda e: e.id)),
        "orphans": _dump(orphans),
    }
    return yaml.safe_dump(data, sort_keys=False)


def _run_key(kind: str, fingerprint: str) -> str:
    return hashlib.sha256(f"{kind}:{fingerprint}".encode("utf-8")).hexdigest()[:16]


def _public_entry(entry: _Entry) -> WireIdEntry:
    return WireIdEntry(
        id=entry.id,
        fingerprint=entry.fingerprint,
        system=entry.system,
        kind=entry.kind,
        run_key=_run_key(entry.kind, entry.fingerprint),
    )


def harness_builder_key(
    harness: "Harness", entries: list[WireIdEntry], physical_entries: list[dict] | None = None
) -> str:
    """Return a stable key for localStorage/exported builder state."""
    labels = [getattr(component, "label", type(component).__name__) for component in harness.components]
    body = [harness.name, *sorted(labels), *sorted(entry.run_key for entry in entries)]
    if physical_entries is not None:
        body.extend(sorted(json.dumps(entry, sort_keys=True) for entry in physical_entries))
    return hashlib.sha256("\n".join(body).encode("utf-8")).hexdigest()[:16]


@dataclass
class _Run:
    entry: _Entry
    prefix: str
    segments: tuple[WireSegment, ...] = ()
    shield: ShieldGroup | None = None
    can_pair: tuple[int, int, int] | None = None


def _segment_override(seg: WireSegment) -> str:
    assigned, original = seg._assigned_wire_id
    return original if seg.wire_id == assigned else seg.wire_id


# ── main entry point ───────────────────────────────────────────────────────


def assign_wire_ids(
    harness: "Harness",
    spec_path: Path | None,
    *,
    persist: bool | None = None,
    check: bool = False,
) -> WireIdAssignment:
    """Assign stable wire IDs to every segment + shield group.

    Loads the sidecar at ``<spec>.wires.yaml`` (if present), preserves any
    fingerprint→id mappings, and mints new IDs for fingerprints not on file
    (per system, NN continues from max+1). Pass ``persist=True`` to write the
    resulting sidecar back.

    If ``spec_path`` is None, IDs are still assigned in-memory but no sidecar
    is written or read (useful for tests). Set ``persist=False`` to read an
    existing sidecar and assign preview IDs without writing it.
    """
    sidecar = _sidecar_path(spec_path) if spec_path else None
    if persist is None:
        persist = sidecar is not None
    current = sidecar.read_text(encoding="utf-8") if sidecar and sidecar.exists() else ""
    wires, orphans = _load_sidecar(current, sidecar) if sidecar else ([], [])
    by_fp = {entry.fingerprint: entry for entry in wires + orphans}
    reserved_ids = {entry.id: entry.fingerprint for entry in by_fp.values()}
    default_system = getattr(harness, "default_system", DEFAULT_SYSTEM)

    next_nn: dict[str, int] = {}
    for entry in by_fp.values():
        nn = _extract_nn(entry.id)
        if nn is not None:
            next_nn[entry.system] = max(next_nn.get(entry.system, 0), nn)

    runs: list[_Run] = []
    graph = harness.resolve()
    all_segments = list(graph.segments)
    graph.require_unambiguous()
    instance_pins = _stable_instance_pins(harness, graph)

    shielded_seg_ids: set[int] = set()
    seen_sg: set[int] = set()
    for sg in harness.shield_groups:
        if sg.single_oval or id(sg) in seen_sg:
            continue
        seen_sg.add(id(sg))
        members = segments_for_shield(sg, all_segments)
        if not members:
            continue
        shielded_seg_ids.update(map(id, members))
        fp = fingerprint_shield(sg, members, instance_pins)
        system = _resolve_shield_system(sg, members, default_system)
        gauge_str = _format_gauge(_dominant_gauge(members))
        source = next((member._source for member in members if member._source is not None), None)
        entry = _Entry(sg.label.strip() if sg.label else "", fp, system, "shield", source)
        runs.append(_Run(entry, f"{system}{gauge_str}SH", tuple(members), shield=sg))

    # ── 1b) CAN bus cables: one ID per adjacent device pair ─────────────
    # CAN segments are shared at the class level (one H / one L segment for
    # the whole bus regardless of device count), so we don't assign IDs to
    # underlying segments — we just compute one ID per (bus, adjacent-pair)
    # for BOM rows and renderer labels.

    # Mark every segment touching a CAN-bus pin as "shielded" for ID purposes,
    # whether or not the port appears on a CanBusLine. CAN ports auto-connect
    # their H/L pins to a shared "To CAN Bus" off-page reference; that plumbing
    # shouldn't surface as an individual wire.
    def _is_can_pin(ep) -> bool:
        return isinstance(ep, Pin) and is_single_oval_pin(ep)

    for seg in all_segments:
        if segment_touches_single_oval_shield(seg) or _is_can_pin(seg.end_a) or _is_can_pin(seg.end_b):
            shielded_seg_ids.add(id(seg))

    for cbl in harness.can_buses:
        # CAN cables always live in their own "CAN" system regardless of the
        # devices' systems — the bus is the system.
        system = "CAN"

        # Pick a representative gauge from any segment touching the bus.
        gauge_seg = next(
            (
                s
                for s in all_segments
                if (isinstance(s.end_a, Pin) and id(s.end_a) in cbl._pin_ids)
                or (isinstance(s.end_b, Pin) and id(s.end_b) in cbl._pin_ids)
            ),
            None,
        )
        gauge_str = _format_gauge(gauge_seg.gauge if gauge_seg is not None else 22)

        for dev_a, dev_b in zip(cbl.devices, cbl.devices[1:]):
            label_a = getattr(dev_a, "_component", None)
            label_a = (label_a.stable_id or label_a.label) if label_a is not None else type(dev_a).__name__
            label_b = getattr(dev_b, "_component", None)
            label_b = (label_b.stable_id or label_b.label) if label_b is not None else type(dev_b).__name__
            fp = f"canbus:{cbl.name}:{label_a}->{label_b}"

            entry = _Entry("", fp, system, "canbus")
            runs.append(_Run(entry, f"{system}{gauge_str}SH", can_pair=(id(cbl), id(dev_a), id(dev_b))))

    for seg in all_segments:
        if id(seg) in shielded_seg_ids or _is_local_segment(seg):
            continue
        fp = segment_fingerprint(seg, instance_pins)
        system = _require_system(seg, default_system)
        entry = _Entry(_segment_override(seg), fp, system, "segment", seg._source)
        runs.append(_Run(entry, f"{system}{_format_gauge(seg.gauge)}{graph.color_for(seg)[:2]}", (seg,)))

    new_wires = [run.entry for run in runs]
    _validate_entries(new_wires, "harness")
    for entry in new_wires:
        existing = by_fp.get(entry.fingerprint)
        if not entry.id and existing is not None:
            entry.id = existing.id
        if not entry.id:
            continue
        owner = reserved_ids.get(entry.id)
        if owner is not None and owner != entry.fingerprint:
            raise ValueError(f"Duplicate wire ID {entry.id!r}: {owner!r} and {entry.fingerprint!r}")
        reserved_ids[entry.id] = entry.fingerprint

    # Retain compatible preview IDs when assigning the same harness again.
    previous_path, previous_ids = harness._preview_wire_ids
    if previous_path != sidecar:
        previous_ids = {}
    preview_ids = {}
    for run in runs:
        entry = run.entry
        if entry.id:
            continue
        prev_id, prev_prefix = previous_ids.get(entry.fingerprint, ("", ""))
        if prev_prefix == run.prefix and prev_id not in reserved_ids:
            entry.id = prev_id
            reserved_ids[prev_id] = entry.fingerprint
            next_nn[entry.system] = max(next_nn.get(entry.system, 0), int(prev_id[len(run.prefix) :]))
            preview_ids[entry.fingerprint] = (entry.id, run.prefix)

    for run in runs:
        entry = run.entry
        while not entry.id:
            nn = next_nn.get(entry.system, 0) + 1
            if nn > 99:
                raise ValueError(f"system {entry.system!r} would exceed 99 wires; split it into multiple systems")
            next_nn[entry.system] = nn
            candidate = f"{run.prefix}{nn:02d}"
            if candidate not in reserved_ids:
                entry.id = candidate
                reserved_ids[candidate] = entry.fingerprint
                preview_ids[entry.fingerprint] = (candidate, run.prefix)

    segment_ids = {id(seg): run.entry.id for run in runs for seg in run.segments}
    shield_ids = {id(run.shield): run.entry.id for run in runs if run.shield is not None}
    can_pair_ids = {run.can_pair: run.entry.id for run in runs if run.can_pair is not None}
    plan = plan_fabrication(
        harness, graph=graph, segment_ids=segment_ids, shield_ids=shield_ids, can_pair_ids=can_pair_ids
    )

    used_fps = {entry.fingerprint for entry in new_wires}
    new_orphans = [entry for entry in orphans + wires if entry.fingerprint not in used_fps]
    changed = False
    if sidecar is not None:
        data = _dump_sidecar_text(new_wires, new_orphans)
        changed = current != data
        if check and changed:
            raise WireIdCheckError(f"wire ID sidecar would change: {sidecar}")
        if persist and changed:
            _write_sidecar(sidecar, data)

    # Publish IDs only after validation and any requested write succeed.
    for run in runs:
        wid = run.entry.id
        if run.shield is not None and not any(seg._projected_from for seg in run.segments):
            run.shield.wire_id = wid
        for seg in run.segments:
            seg._assigned_wire_id = (wid, _segment_override(seg))
            seg.wire_id = wid

    for seg in all_segments:
        if id(seg) not in segment_ids and seg._assigned_wire_id[0] is not None:
            seg.wire_id = _segment_override(seg)
            seg._assigned_wire_id = (None, "")

    harness._can_pair_ids = can_pair_ids
    harness._preview_wire_ids = (sidecar, preview_ids)
    assignment = WireIdAssignment(
        entries=[_public_entry(e) for e in new_wires],
        orphans=[_public_entry(e) for e in new_orphans],
        sidecar_path=sidecar,
        changed=changed,
        plan=plan,
    )
    harness._wire_id_assignment = assignment
    return assignment


def _extract_nn(wire_id: str) -> int | None:
    """Pull the trailing 2-digit NN out of a wire ID like 'AVI22B_07' or 'AVI22SH03A'."""
    s = wire_id
    if s and s[-1].isalpha() and not s[-1].isdigit():
        s = s[:-1]
    if len(s) < 2 or not s[-2:].isdigit():
        return None
    try:
        return int(s[-2:])
    except ValueError:
        return None


def _dominant_gauge(segs: list[WireSegment]):
    counts: dict = {}
    for s in segs:
        counts[s.gauge] = counts.get(s.gauge, 0) + 1
    if not counts:
        return 22
    return max(counts.items(), key=lambda kv: kv[1])[0]
