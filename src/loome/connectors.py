"""Optional connector geometry. Coordinates describe the mating face with the key up."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import isfinite
from types import MappingProxyType


@dataclass(frozen=True)
class Cavity:
    number: int | str
    x: float
    y: float
    contact: str = ""
    reserved: bool = False

    def __post_init__(self):
        if not str(self.number).strip() or not isfinite(self.x) or not isfinite(self.y):
            raise ValueError("Cavities require a number and finite coordinates")


@dataclass(frozen=True)
class ConnectorFace:
    name: str
    cavities: tuple[Cavity, ...]
    part_number: str = ""
    contact: str = ""

    def __post_init__(self):
        object.__setattr__(self, "cavities", tuple(self.cavities))
        if not self.name.strip() or not self.cavities:
            raise ValueError("A connector face needs a name and at least one cavity")
        if len({str(c.number) for c in self.cavities}) != len(self.cavities):
            raise ValueError(f"Duplicate cavity number on {self.name}")
        if len({(c.x, c.y) for c in self.cavities}) != len(self.cavities):
            raise ValueError(f"Overlapping cavities on {self.name}")

    def mirrored(self) -> tuple[Cavity, ...]:
        """Reverse the horizontal axis while preserving numbers and the top key."""
        xs = [c.x for c in self.cavities]
        span = min(xs) + max(xs)
        return tuple(replace(c, x=span - c.x) for c in self.cavities)

    def mate(self, name: str, *, part_number: str = "", contact: str = "") -> ConnectorFace:
        """Create the opposite mating face. Contact hardware belongs to each half."""
        return ConnectorFace(name, tuple(replace(c, contact="") for c in self.mirrored()), part_number, contact)


def equipment_faces(harness):
    """Use the component label alone for a face covering its direct pins."""
    for component in harness.components:
        if isinstance(component.face, ConnectorFace):
            yield component.label, component
        for slot, connector in component._connectors.items():
            if isinstance(connector.face, ConnectorFace):
                yield f"{component.label}.{slot}", connector


@dataclass(frozen=True)
class MatingPair:
    first: ConnectorFace
    second: ConnectorFace
    first_sides: Mapping[int | str, str]

    def __post_init__(self):
        if self.first.name == self.second.name:
            raise ValueError("Give the two halves distinct names")
        expected = {str(c.number): (c.x, c.y, c.reserved) for c in self.first.mirrored()}
        actual = {str(c.number): (c.x, c.y, c.reserved) for c in self.second.cavities}
        if actual != expected:
            raise ValueError("Mating halves must have matching cavity numbers and mirrored positions")
        sides = {str(k): v for k, v in self.first_sides.items()}
        if len(sides) != len(self.first_sides) or not sides.keys() <= expected.keys():
            raise ValueError("Duplicate or unknown cavity in first_sides")
        if any(side not in ("A", "B") for side in sides.values()):
            raise ValueError("first_sides must select A or B for each assigned cavity")
        object.__setattr__(self, "first_sides", MappingProxyType(sides))
