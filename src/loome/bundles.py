"""Physical bundle topology: breakouts, attachments, derived wire lengths.

A `Bundle` is a tree of `Breakout` nodes joined by trunk edges (each edge has
a length). Component connectors, direct-pin components, terminals, and splice
nodes are attached to breakouts with a `leg_length` — the stub that exits the
trunk to reach that endpoint.

Once a bundle is `freeze()`d, `Harness.resolved_length(seg)` can compute any
wire's total length as `leg_a + distance(bk_a, bk_b) + leg_b`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from types import MappingProxyType
from typing import TYPE_CHECKING

from ._internal.attachments import AttachmentEndpoint, AttachmentTarget, describe_attachment_target
from ._internal.endpoints import endpoint_label
from .disconnects import Disconnect
from .model import Pin, SupplyTerminal

if TYPE_CHECKING:
    from .harness import Harness


def _check_length(value: float | None) -> None:
    if value is not None and (not isfinite(value) or value < 0):
        raise ValueError("Bundle dimensions must be finite and nonnegative or None")


@dataclass(frozen=True, kw_only=True)
class BundleSizing:
    """Outside diameters in mm by tracking ID and an explicit area packing fraction."""

    diameters_mm: Mapping[str, float]
    packing_fraction: float

    def __post_init__(self):
        if not 0 < self.packing_fraction <= 1:
            raise ValueError("packing_fraction must be greater than zero and at most one")
        for name, diameter in self.diameters_mm.items():
            if not isfinite(diameter) or diameter <= 0:
                raise ValueError(f"Outside diameter for {name!r} must be positive and finite")
        object.__setattr__(self, "diameters_mm", MappingProxyType(dict(self.diameters_mm)))


@dataclass
class Attachment:
    breakout: "Breakout"
    target: AttachmentTarget
    leg_length: float | None


@dataclass
class Breakout:
    id: str
    bundle: "Bundle"
    parent: "Breakout | None" = None
    length_from_parent: float | None = 0.0
    attachments: list[Attachment] = field(default_factory=list)
    passthrough: str | None = None

    def attach(self, target: AttachmentTarget, leg_length: float | None) -> Attachment:
        _check_length(leg_length)
        att = Attachment(breakout=self, target=target, leg_length=leg_length)
        self.attachments.append(att)
        return att

    def path_to_root(self) -> list["Breakout"]:
        path: list[Breakout] = []
        node: Breakout | None = self
        while node is not None:
            path.append(node)
            node = node.parent
        return path


@dataclass
class Bundle:
    name: str
    _breakouts: list[Breakout] = field(default_factory=list)
    _root: Breakout | None = None
    _frozen: bool = False
    _attachment_by_target: dict[int, Attachment] = field(default_factory=dict)

    @property
    def root(self) -> Breakout | None:
        return self._root

    @property
    def breakouts(self) -> list[Breakout]:
        return list(self._breakouts)

    def breakout(
        self,
        id: str,
        *,
        after: Breakout | None = None,
        length: float | None = 0.0,
        passthrough: str | None = None,
    ) -> Breakout:
        if self._frozen:
            raise RuntimeError(f"Bundle {self.name!r} is frozen; cannot add more breakouts")
        if after is None and self._root is not None:
            raise ValueError(
                f"Bundle {self.name!r} already has a root ({self._root.id!r}); pass after=<parent> for breakout {id!r}"
            )
        if after is not None and after.bundle is not self:
            raise ValueError(f"Breakout {after.id!r} belongs to a different bundle")
        if passthrough is not None and (after is None or not passthrough.strip()):
            raise ValueError("A named passthrough requires a parent breakout and a nonblank name")
        _check_length(length)
        bk = Breakout(id=id, bundle=self, parent=after, length_from_parent=length, passthrough=passthrough)
        self._breakouts.append(bk)
        if after is None:
            self._root = bk
        return bk

    def freeze(self) -> None:
        if self._frozen:
            return
        if self._root is None:
            raise ValueError(f"Bundle {self.name!r} has no root breakout")

        # Reachability check: every breakout must be connected to the root.
        reachable: set[int] = set()
        stack: list[Breakout] = [self._root]
        while stack:
            node = stack.pop()
            if id(node) in reachable:
                raise ValueError(f"Bundle {self.name!r} contains a cycle at breakout {node.id!r}")
            reachable.add(id(node))
            for child in self._children_of(node):
                stack.append(child)
        orphaned = [bk.id for bk in self._breakouts if id(bk) not in reachable]
        if orphaned:
            raise ValueError(f"Bundle {self.name!r} has orphan breakouts: {orphaned!r}")

        # Build target→attachment index; reject double-attached targets.
        for bk in self._breakouts:
            for att in bk.attachments:
                key = id(att.target)
                if key in self._attachment_by_target:
                    prev = self._attachment_by_target[key]
                    raise ValueError(
                        f"Target {describe_attachment_target(att.target)!r} attached twice in bundle "
                        f"{self.name!r}: breakouts {prev.breakout.id!r} and {bk.id!r}"
                    )
                self._attachment_by_target[key] = att

        self._frozen = True

    def path(self, a: Breakout, b: Breakout) -> list[Breakout]:
        """Ordered breakouts actually traversed, including the common ancestor once."""
        if a.bundle is not self or b.bundle is not self:
            raise ValueError("distance() requires two breakouts from this bundle")
        left = a.path_to_root()
        ancestors = {id(node): i for i, node in enumerate(left)}
        right = b.path_to_root()
        for i, node in enumerate(right):
            if id(node) in ancestors:
                return left[: ancestors[id(node)] + 1] + right[:i][::-1]
        raise ValueError(f"Breakouts {a.id!r} and {b.id!r} have no common ancestor")

    def distance(self, a: Breakout, b: Breakout) -> float | None:
        lengths = _sections(self.path(a, b))
        return None if None in lengths else sum(lengths, 0.0)

    def attachment_for(self, endpoint: AttachmentEndpoint) -> Attachment | None:
        """Return the Attachment covering this endpoint, or None.

        Pins defer to their owning connector (or direct-pin component). When a
        pin is class-level (no connector/component instance), fall back to any
        attached instance of its connector/component class — resolving to a
        unique match, or None if zero or ambiguous. This is what lets
        class-level ``GSU25.J252.x.connect(GMU11.J111.y)`` wires find their
        physical endpoints via the attached instances.
        """
        if not self._frozen:
            raise RuntimeError(f"Bundle {self.name!r} must be frozen before lookup")

        keys: list[int] = []
        if isinstance(endpoint, Pin):
            if endpoint._connector is not None:
                keys.append(id(endpoint._connector))
            if endpoint._component is not None:
                keys.append(id(endpoint._component))
        else:
            keys.append(id(endpoint))
            if isinstance(endpoint, SupplyTerminal):
                keys.append(id(endpoint.device))

        for k in keys:
            att = self._attachment_by_target.get(k)
            if att is not None:
                return att

        # Class-pin fallback only when no instance owner exists; an instance
        # pin that failed the direct lookup is genuinely unattached.
        if isinstance(endpoint, Pin) and endpoint._connector is None and endpoint._component is None:
            cls = endpoint._connector_class or endpoint._component_class
            if cls is not None:
                candidates = [att for att in self._attachment_by_target.values() if isinstance(att.target, cls)]
                if len(candidates) == 1:
                    return candidates[0]
        return None

    def _children_of(self, node: Breakout) -> list[Breakout]:
        return [bk for bk in self._breakouts if bk.parent is node]


def _sections(path: list[Breakout]) -> tuple[float | None, ...]:
    return tuple((a if a.parent is b else b).length_from_parent for a, b in zip(path, path[1:]))


@dataclass(frozen=True)
class Route:
    """Physical path in run order, before unit conversion and cut allowances."""

    status: str
    from_target: str
    to_target: str
    from_bundle: str | None
    to_bundle: str | None
    from_leg: float | None
    to_leg: float | None
    breakouts: tuple[str, ...] = ()
    sections: tuple[float | None, ...] = ()

    @property
    def length(self) -> float | None:
        if self.from_leg is None or self.to_leg is None or not self.breakouts or None in self.sections:
            return None
        return self.from_leg + sum(self.sections, 0.0) + self.to_leg


def _target_name(endpoint: AttachmentEndpoint, attachment: Attachment | None) -> str:
    if attachment:
        return describe_attachment_target(attachment.target)
    if isinstance(endpoint, Pin):
        owner = endpoint._connector or endpoint._component
        return describe_attachment_target(owner) if owner else endpoint_label(endpoint)
    return describe_attachment_target(endpoint)


def resolve_route(harness: Harness, start: AttachmentEndpoint, end: AttachmentEndpoint) -> Route:
    """Choose a split run's disconnect attachment from the device's bundle."""
    a = harness._attachment_for(start)
    b = harness._attachment_for(end)
    # Without the device attachment, a global lookup might select the opposite half.
    if isinstance(start, Disconnect):
        a = b.breakout.bundle.attachment_for(start) if b else None
    elif isinstance(end, Disconnect):
        b = a.breakout.bundle.attachment_for(end) if a else None
    path = []
    sections = ()
    if a is None or b is None:
        status = "unattached" if a is b else ("missing_from" if a is None else "missing_to")
    elif a.breakout.bundle is not b.breakout.bundle:
        status = "different_bundles"
    else:
        path = a.breakout.bundle.path(a.breakout, b.breakout)
        sections = _sections(path)
        status = "unmeasured" if None in (a.leg_length, b.leg_length, *sections) else "resolved"
    return Route(
        status,
        _target_name(start, a),
        _target_name(end, b),
        a.breakout.bundle.name if a else None,
        b.breakout.bundle.name if b else None,
        a.leg_length if a else None,
        b.leg_length if b else None,
        tuple(node.id for node in path),
        sections,
    )
