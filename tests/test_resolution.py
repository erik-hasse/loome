import asyncio

from loome import (
    Bundle,
    CanBus,
    CanBusLine,
    Component,
    Connector,
    Disconnect,
    Fuse,
    Harness,
    Pin,
    Shield,
    System,
    assign_wire_ids,
)
from loome.bom import build_bom
from loome.renderers.builder import physical_label


class Device(Component):
    power = Pin(1)
    signal = Pin(2)


def test_graph_indexes_only_effective_connections():
    class Box(Device):
        pass

    base = Box.power.connect(Fuse("common"))
    first, second = Box("First"), Box("Second")
    own = first.power.connect(Fuse("own"))
    graph = Harness("network", components=[first, second]).resolve()
    assert graph.connections_for(first.power) == (own,)
    assert graph.connections_for(second.power) == (base,)
    assert graph.instances_for(Box.power) == (second.power,)


def test_reversed_return_uses_the_same_physical_side():
    a, b = Device("start"), Device("end")
    disc = Disconnect("join")
    with Shield(label="Cable"):
        forward = a.power.connect(b.power)
        reverse = b.signal.connect(a.signal)
    disc.between(a.power, b.power)
    disc.between(a.signal, b.signal)
    h = Harness("fixture")
    h.autodetect(locals())
    plan = assign_wire_ids(h, None).plan
    assert plan.labels_for_segment(forward) == ("CableA", "CableB")
    assert plan.labels_for_segment(reverse) == ("CableB", "CableA")
    assert physical_label(h, reverse, a.signal) == physical_label(h, forward, a.power) == "CableA"


def test_concurrent_contexts_are_isolated():
    async def connect(code):
        with System(code), Shield() as shield:
            await asyncio.sleep(0)
            segment = Device().power.connect(Fuse(code))
            assert segment.system == code
            assert segment.shield_group is shield.group

    async def run():
        await asyncio.gather(connect("A"), connect("B"))

    asyncio.run(run())


def test_can_physical_length_includes_both_legs_and_resolves_split():
    class Node(Component):
        class J(Connector):
            can = CanBus(1, 2)

        def can_terminate(self):
            self.J.can.terminate()

    a, b, c = Node("A"), Node("B"), Node("C")
    bus = CanBusLine("Main", devices=[a.J, b.J, c.J])
    disc = Disconnect("Root")
    disc.between(b.J.can, c.J.can)
    wing = Bundle("wing")
    root = wing.breakout("a")
    root.attach(a.J, leg_length=4)
    tap = wing.breakout("b", after=root, length=50)
    tap.attach(b.J, leg_length=7)
    tap.attach(disc, leg_length=1)
    cabin = Bundle("cabin")
    end = cabin.breakout("end")
    end.attach(c.J, leg_length=3)
    end.attach(disc, leg_length=2)
    h = Harness("network")
    h.autodetect(locals())
    assign_wire_ids(h, None)
    runs = build_bom(h).shielded_cables
    assert [(row.cable_id, row.length, row.system) for row in runs] == [
        ("CAN22SH01", 61, "CAN"),
        ("CAN22SH02A", 8, "CAN"),
        ("CAN22SH02B", 5, "CAN"),
    ]
