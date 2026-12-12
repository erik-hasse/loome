"""Build a renderer-independent connector schedule from resolved physical runs."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from .connectors import ConnectorFace
from .exports import _render_json
from .terminations import _termination_rows
from .validation import _face_diagnostics, _identity_diagnostics
from .wire_ids import assign_wire_ids

if TYPE_CHECKING:
    from .harness import Harness


@dataclass(frozen=True)
class FacePosition:
    number: str
    x: float
    y: float
    status: str
    signal: str
    markings: tuple[str, ...]
    contact: str
    notes: tuple[str, ...]

    @property
    def display_marking(self) -> str:
        return " / ".join((*self.markings, *self.notes)) or ("—" if self.status == "wired" else self.status)


@dataclass(frozen=True)
class FaceSheet:
    connector: str
    half: str
    part_number: str
    positions: tuple[FacePosition, ...]


def _sheet(key: str, face: ConnectorFace, entries: dict) -> FaceSheet:
    positions = []
    for cavity in face.cavities:
        number = str(cavity.number)
        rows = entries.get(number, ())
        signals = tuple(dict.fromkeys(signal for signal, _, _, _ in rows if signal))
        markings = tuple(dict.fromkeys(label for _, _, label, _ in rows if label))
        notes = tuple(dict.fromkeys(note for _, _, _, note in rows if note))
        status = "reserved" if cavity.reserved else "unused"
        if any(active for _, active, _, _ in rows):
            status = "wired"
        positions.append(
            FacePosition(
                number, cavity.x, cavity.y, status, " / ".join(signals), markings, cavity.contact or face.contact, notes
            )
        )
    return FaceSheet(key, face.name, face.part_number, tuple(positions))


def _disconnect_sheets(disc, plan):
    pair = disc.mating
    halves = {face.name: defaultdict(list) for face in (pair.first, pair.second)}
    unmarked = {r.cable_id for r in plan.cables if not r.marked}
    pins = {str(pin.number): pin for pin in disc._pins.values()}
    for label, bindings in plan.cavities.items():
        for binding in bindings:
            if binding.disconnect != disc.id:
                continue
            key = str(binding.pin)
            pin = pins[key]
            signal = pin.signal_name
            if pin._shield_group is not None:
                signal = "Shield drain"
            elif not signal and pin._segment is not None:
                segment = pin._segment
                at_a = plan.run_id_at(segment, segment.end_a) == label
                signal = getattr(segment.end_a if at_a else segment.end_b, "signal_name", "")
            marking = "" if label in unmarked else label
            halves[binding.half][key].append((signal, True, marking, "" if marking else "unmarked"))
    for number, pin in disc._pins.items():
        if pin._segments or pin._shield_group is not None:
            if not all(rows[str(number)] for rows in halves.values()):
                raise ValueError(f"{disc.id} cavity {number} has no matching physical run on both halves")
    return _sheet(disc.id, pair.first, halves[pair.first.name]), _sheet(disc.id, pair.second, halves[pair.second.name])


def build_faces(harness: Harness, name: str | None = None) -> list[FaceSheet]:
    """Select declared equipment connectors by component.slot or inline pairs by ID."""
    plan = (harness._wire_id_assignment or assign_wire_ids(harness, None)).plan
    issues = _face_diagnostics(harness, plan.graph)
    issues.extend(
        d
        for d in _identity_diagnostics(harness, plan.graph)
        if d.code in ("duplicate-component-label", "duplicate-pin-number")
    )
    if issues:
        raise ValueError(issues[0].message)
    sheets = []
    for component in harness.components:
        for slot, connector in component._connectors.items():
            key = f"{component.label}.{slot}"
            if not isinstance(connector.face, ConnectorFace) or name is not None and name != key:
                continue
            entries = defaultdict(list)
            for row in _termination_rows(harness, plan=plan, owner=connector):
                note = {"local": "local", "can_stub": "CAN stub"}.get(row["status"], "")
                if row["wire_id"] and not row["label"]:
                    note = "unmarked"
                entries[str(row["pin"])].append((row["signal"], row["status"] != "unconnected", row["label"], note))
            sheets.append(_sheet(key, connector.face, entries))
    for disc in harness.disconnects:
        if disc.mating is not None and (name is None or name == disc.id):
            sheets.extend(_disconnect_sheets(disc, plan))
    if not sheets:
        if name is not None:
            raise ValueError(f"No connector face named {name!r}")
        raise ValueError("No faces declared. Set Connector.face or supply Disconnect(mating=...).")
    return sheets


def render_faces_json(harness: Harness, name: str | None = None) -> str:
    return _render_json(harness, view="mating", key="up", faces=[asdict(sheet) for sheet in build_faces(harness, name)])
