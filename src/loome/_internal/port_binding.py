"""Shared descriptor and connection builder for composite ports."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import DrainSpec, Pin, ShieldGroup, WireColor, WireSegment, resolve_drain


@dataclass
class PortConnection:
    """Return value from port ``connect()`` methods, used by :class:`PortBuilder`."""

    primary_segment: WireSegment | None = None
    local_sg: ShieldGroup | None = None
    remote_sg: ShieldGroup | None = None
    gnd_segment: WireSegment | None = None
    segments: list[WireSegment] = field(default_factory=list)

    def all_segments(self) -> list[WireSegment]:
        result: list[WireSegment] = []
        for seg in [*self.segments, self.primary_segment, self.gnd_segment]:
            if seg is not None and not any(existing is seg for existing in result):
                result.append(seg)
        return result


class PortBuilder:
    """Fluent modifier returned by ``port >> other``.

    ``connect()`` is called immediately; modifiers mutate the already-created
    segments and shield groups rather than deferring execution.
    """

    def __init__(self, conn: PortConnection) -> None:
        self._conn = conn

    def _segments(self) -> list[WireSegment]:
        return self._conn.all_segments()

    def gauge(self, value: int | str) -> "PortBuilder":
        for seg in self._segments():
            seg.gauge = value
        return self

    def color(self, value: WireColor) -> "PortBuilder":
        for seg in self._segments():
            seg.color = value
        return self

    def system(self, value: str) -> "PortBuilder":
        for seg in self._segments():
            seg.system = value
        return self

    def ground(self, value: bool) -> "PortBuilder":
        if not value and self._conn.gnd_segment is not None:
            seg = self._conn.gnd_segment
            seg.end_a._connections.remove(seg)
            if isinstance(seg.end_b, Pin):
                seg.end_b._connections.remove(seg)
            if seg in self._conn.segments:
                self._conn.segments.remove(seg)
            self._conn.gnd_segment = None
        return self

    def drain(self, value: DrainSpec = "block") -> "PortBuilder":
        resolved = resolve_drain(value)
        if self._conn.local_sg is not None:
            self._conn.local_sg.drain = resolved
        if self._conn.remote_sg is not None:
            self._conn.remote_sg.drain_remote = resolved
        return self

    def drain_remote(self, value: DrainSpec = "block") -> "PortBuilder":
        resolved = resolve_drain(value)
        if self._conn.local_sg is not None:
            self._conn.local_sg.drain_remote = resolved
        if self._conn.remote_sg is not None:
            self._conn.remote_sg.drain = resolved
        return self

    def notes(self, value: str, *, pin: Pin | None = None) -> "PortBuilder":
        """Annotate the primary conductor or the conductor touching a specific pin at either end."""
        if pin is None:
            segment = self._conn.primary_segment
        else:
            matches = [s for s in self._segments() if pin is s.end_a or pin is s.end_b]
            if len(matches) != 1:
                raise ValueError("The selected pin must identify exactly one connected conductor")
            segment = matches[0]
        if segment is not None:
            segment.notes = value
        return self

    def notes_all(self, value: str) -> "PortBuilder":
        """Annotate all conductors still present in the connection."""
        for segment in self._segments():
            segment.notes = value
        return self


class Port:
    """Descriptor base for composite-pin ports.

    Subclasses must:
      * list the pin-attribute names in ``_pin_attrs`` (tuple of strings,
        corresponding to ``self._<name>`` attributes set by ``__init__``).
      * create those inner Pin objects in ``__init__``.

    The base class handles injecting inner pins onto the owning class at
    ``__set_name__`` time (as ``<port_name>_<pin_attr>``) and returning a
    bound copy at instance access time so connections resolve to the right
    instance rather than the class-level template.
    """

    _pin_attrs: tuple[str, ...] = ()

    def __init__(self) -> None:
        self._attr_name: str = ""

    def _inner_pins(self) -> list[Pin]:
        return [p for p in (getattr(self, f"_{n}", None) for n in self._pin_attrs) if isinstance(p, Pin)]

    def __set_name__(self, owner: type, name: str) -> None:
        self._attr_name = name
        for pin_name in self._pin_attrs:
            pin = getattr(self, f"_{pin_name}", None)
            if pin is not None:
                setattr(owner, f"{name}_{pin_name}", pin)

    def __get__(self, obj: object | None, objtype: type | None = None):
        """Return a copy bound to one component/connector instance.

        Binding is intentionally stateful: each owner instance gets its own
        shield group, injected inner pins are rebound to it, and any existing
        segments touching those pins are synced to the endpoint-side shield
        fields stored on the segment.
        """
        if obj is None:
            return self
        bound = object.__new__(type(self))
        bound.__dict__.update(self.__dict__)
        bound_sg = self._bound_shield_group(obj)
        if bound_sg is not None:
            bound._sg = bound_sg
        for pin_name in self._pin_attrs:
            self._bind_instance_pin(obj, bound, pin_name, bound_sg)
        return bound

    def _bound_shield_group(self, obj: object) -> ShieldGroup | None:
        """Return or create this owner instance's copy of the template shield."""
        template_sg = getattr(self, "_sg", None)
        if not isinstance(template_sg, ShieldGroup):
            return None
        sg_attr = f"_{self._attr_name}_shield_group"
        bound_sg = getattr(obj, sg_attr, None)
        if bound_sg is None:
            bound_sg = ShieldGroup(
                label=template_sg.label,
                pins=[],
                drain=template_sg.drain,
                drain_remote=template_sg.drain_remote,
                single_oval=template_sg.single_oval,
                cable_only=template_sg.cable_only,
            )
            setattr(obj, sg_attr, bound_sg)
        return bound_sg

    def _bind_instance_pin(self, obj: object, bound: "Port", pin_name: str, bound_sg: ShieldGroup | None) -> None:
        """Attach an injected instance pin to the bound port and shield group."""
        inst_pin = getattr(obj, f"{self._attr_name}_{pin_name}", None)
        if inst_pin is None:
            return
        setattr(bound, f"_{pin_name}", inst_pin)
        if bound_sg is None:
            return
        inst_pin.shield_group = bound_sg
        if not any(p is inst_pin for p in bound_sg.pins):
            bound_sg.pins.append(inst_pin)
        self._sync_pin_segment_shields(inst_pin, bound_sg)

    @staticmethod
    def _sync_pin_segment_shields(pin: Pin, sg: ShieldGroup) -> None:
        """Keep segment endpoint shield ownership aligned after port binding."""
        for seg in pin._connections:
            if seg.end_a is pin:
                seg.end_a_shield_group = sg
            elif seg.end_b is pin:
                seg.end_b_shield_group = sg
