"""Fictional housings with a keyed, staggered cavity pattern."""

from loome import Cavity, Component, Connector, ConnectorFace, Disconnect, Harness, MatingPair, Pin

plug = ConnectorFace(
    "Panel plug",
    (
        Cavity(1, 0, 0),
        Cavity(2, 1, 0),
        Cavity(3, 2, 0),
        Cavity("X", 0.5, 1, contact="Large socket"),
        Cavity("Y", 1.5, 1, reserved=True),
    ),
    part_number="DEMO-P5",
    contact="Socket",
)
mate = plug.mate("Remote receptacle", part_number="DEMO-R5", contact="Pin")
joint = Disconnect("D1", mating=MatingPair(plug, mate, first_sides={1: "A", 2: "B", "X": "A"}))


class Unit(Component):
    class J1(Connector):
        face = ConnectorFace("Equipment", (Cavity(1, 0, 0), Cavity(2, 1, 0), Cavity(3, 2, 0)), contact="Pin")
        tx = Pin(1, "Data out")
        rx = Pin(2, "Data in")
        power = Pin(3, "Supply")


panel, remote = Unit("Panel"), Unit("Remote")
panel.J1.tx.connect(remote.J1.rx, wire_id="OUT")
remote.J1.tx.connect(panel.J1.rx, wire_id="RETURN")
panel.J1.power.connect(remote.J1.power, wire_id="FEED")
joint.between(panel.J1.tx, remote.J1.rx, pins=[1])
joint.between(remote.J1.tx, panel.J1.rx, pins=[2])
joint.between(panel.J1.power, remote.J1.power, pins=["X"])
harness = Harness("Connector demo")
