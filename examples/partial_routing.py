"""A fictional branched harness. Try 'loome routes examples/partial_routing.py'."""

from loome import Bundle, Component, Disconnect, Harness, LengthPolicy, Pin, Shield


class Controller(Component):
    supply = Pin(1)
    data_high = Pin(2)
    data_low = Pin(3)
    sense = Pin(4)


class Remote(Component):
    supply = Pin(1)
    data_high = Pin(2)
    data_low = Pin(3)


class Indicator(Component):
    sense = Pin(1)


panel = Controller("Controller")
remote = Remote("Remote")
indicator = Indicator("Indicator")
joint = Disconnect("Joint")
panel.supply.connect(remote.supply, wire_id="FEED")
joint.between(panel.supply, remote.supply)
with Shield(label="DATA"):
    panel.data_high.connect(remote.data_high)
    panel.data_low.connect(remote.data_low)
joint.between(panel.data_high, remote.data_high)
joint.between(panel.data_low, remote.data_low)
panel.sense.connect(indicator.sense, wire_id="SENSE")

main = Bundle("Main")
head = main.breakout("panel")
fork = main.breakout("fork", after=head, length=18)
side = main.breakout("side", after=fork, length=None)
head.attach(panel, leg_length=4)
fork.attach(joint, leg_length=2)
side.attach(indicator, leg_length=3)

branch = Bundle("Branch")
tip = branch.breakout("tip")
tip.attach(joint, leg_length=1)
tip.attach(remote, leg_length=None)

harness = Harness("Routing demo", length_unit="in", length_policy=LengthPolicy(extra_per_end=1))
