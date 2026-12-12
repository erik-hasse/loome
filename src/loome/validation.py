"""Structured diagnostics for a loaded wiring harness."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from .model import GroundSymbol, Pin, ShieldDrainTerminal
from .ports import RS232, Thermocouple

if TYPE_CHECKING:
    from .harness import Harness


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    severity: Literal["error", "warning"] = "warning"


def validate(harness: Harness) -> list[Diagnostic]:
    """Validate bundle coverage and physical endpoint identities."""
    diagnostics = [Diagnostic("bundle-topology", message) for message in harness.validate_bundles()]
    active_endpoints = {id(end) for seg in harness.segments() for end in (seg.end_a, seg.end_b)}
    active_endpoints.update(
        id(drain) for group in harness.shield_groups for drain in (group.drain, group.drain_remote) if drain is not None
    )

    seen_labels: set[str] = set()
    for comp in harness.components:
        if comp.label in seen_labels:
            diagnostics.append(
                Diagnostic(
                    "duplicate-component-label", f"component label {comp.label!r} is used more than once", "error"
                )
            )
        seen_labels.add(comp.label)
        diagnostics.extend(_pin_diagnostics(comp, comp.label, active_endpoints))
        for name, connector in comp._connectors.items():
            diagnostics.extend(_pin_diagnostics(connector, f"{comp.label}.{name}", active_endpoints))

    scope_by_terminal = {
        id(terminal): block
        for block in (*harness.fuse_blocks, *harness.cb_banks)
        for terminal in block.positions.values()
    }
    terminals = {id(terminal): terminal for terminal in harness.terminals}
    for scope in scope_by_terminal.values():
        terminals.update((id(terminal), terminal) for terminal in scope.positions.values())

    seen_terminals: set[tuple[type, int, str]] = set()
    for terminal in terminals.values():
        if isinstance(terminal, ShieldDrainTerminal) or (isinstance(terminal, GroundSymbol) and terminal.local):
            continue
        scope = scope_by_terminal.get(id(terminal))
        key = (type(terminal), id(scope), terminal.id)
        location = f" in {scope.id!r}" if scope is not None else ""
        if key in seen_terminals:
            diagnostics.append(
                Diagnostic(
                    "duplicate-terminal-id",
                    f"{type(terminal).__name__} ID {terminal.id!r} is used more than once{location}",
                    "error",
                )
            )
        seen_terminals.add(key)
        if scope is None and id(terminal) not in active_endpoints:
            diagnostics.append(
                Diagnostic("disconnected-terminal", f"{type(terminal).__name__} {terminal.id!r} has no active wiring")
            )
    return diagnostics


def _pin_diagnostics(owner: object, label: str, active_endpoints: set[int]) -> list[Diagnostic]:
    by_number: dict[str, dict[int, Pin]] = defaultdict(dict)
    for name, pin in vars(owner).items():
        if not isinstance(pin, Pin):
            continue
        effective_pin = pin if pin._connections else getattr(type(owner), name, pin)
        if id(effective_pin) in active_endpoints:
            by_number[str(pin.number)][id(pin)] = pin

    # Thermocouple leads use conductor colors as their pin labels. Multiple
    # RS232 ports can also name the same physical signal-ground cavity.
    shared_ground_ids: set[int] = set()
    lead_ids: set[int] = set()
    for cls in type(owner).__mro__:
        for name in vars(cls):
            port = getattr(type(owner), name, None)
            if isinstance(port, RS232):
                shared_ground_ids.add(id(getattr(owner, f"{name}_gnd", None)))
            elif isinstance(port, Thermocouple):
                lead_ids.update(id(getattr(owner, f"{name}_{attr}", None)) for attr in port._pin_attrs)

    diagnostics = []
    for number, all_pins in by_number.items():
        pins = {key: pin for key, pin in all_pins.items() if key not in lead_ids}
        if len(pins) < 2 or pins.keys() <= shared_ground_ids:
            continue
        signals = ", ".join(pin.signal_name for pin in pins.values())
        diagnostics.append(
            Diagnostic(
                "duplicate-pin-number", f"{label} pin {number} is assigned to multiple signals ({signals})", "error"
            )
        )
    return diagnostics
