# loome

A Python tool for describing and visualizing aircraft wiring harnesses. Write a spec file in plain Python, then render schematic SVGs, bundle layout diagrams, bills of materials, and fuse schedules from it.

Open the [interactive architecture guide](docs/architecture.html) locally to explore the data flow, trace an installed wire, and find the source files and tests for each command.

## Installation

```
pip install loome
```

## Quick start

```python
# my_harness.py
from loome import Component, Connector, Fuse, GroundSymbol, Harness, Pin, SpliceNode


class PowerSupply(Component):
    class J1(Connector):
        positive = Pin(1, "12V Out")
        ground = Pin(2, "Ground")


class LoadDevice(Component):
    class J1(Connector):
        power = Pin(1, "Power In")
        ground = Pin(2, "Ground")
        signal = Pin(3, "Signal Out")


class Display(Component):
    class J1(Connector):
        power = Pin(1, "Power")
        ground = Pin(2, "Ground")
        data_in = Pin(3, "Data In")


psu = PowerSupply("Power Supply")
device = LoadDevice("Load Device")
display = Display("Display")

f1 = Fuse("F1", amps=5)
sp1 = SpliceNode("SP1", label="Power Splice")
gnd = GroundSymbol("GND")

psu.J1.positive >> f1
f1 >> sp1
sp1 >> device.J1.power
sp1 >> display.J1.power

psu.J1.ground >> gnd
device.J1.ground >> gnd
display.J1.ground >> gnd

device.J1.signal >> display.J1.data_in

harness = Harness("My Harness", length_unit="in")
```

```
loome render my_harness.py -o my_harness.svg
```

Rendered output (`examples/minimal.svg`):

![Minimal harness schematic](examples/minimal.svg)

---

## CLI reference

Every subcommand takes a spec file as its first positional argument. The spec must assign a `Harness` instance to a module-level variable named `harness`.

Commands read an existing `<spec>.wires.yaml` sidecar when present so wire IDs stay stable, but they do not update that
file unless `--write-wire-ids` is passed. Specs run as trusted Python code with access to your files and environment.
Report and drawing commands check output paths against input specs and registries. They preview IDs
and persist requested registry changes after output succeeds.

Only run specs and imported modules you trust. The loader supplies `__file__`, `__name__` and sibling imports.

### Using the library

```python
from pathlib import Path
from loome import assign_wire_ids, load_spec, validate

path = Path("examples/minimal.py")
harness = load_spec(path)
assignment = assign_wire_ids(harness, path, persist=False)
graph = assignment.plan.graph
for label, run in assignment.plan.runs():
    print(label, run.from_label, run.to_label)
for issue in validate(harness):
    print(issue.code, issue.message)
```

`load_spec` autodetects objects and raises `SpecLoadError` on load failures. `harness.resolve()` binds disconnects
and returns a `ResolvedGraph`. Use `graph.connections_for(pin)` to query effective wiring and
`graph.instances_for(class_pin)` to look up instances using a class connection. The index references the DSL
objects. Each harness owns its resolved copies of class wires, even for a single instance.
Use `graph.template_for(segment)` to find the original declaration. After changing the spec, resolve and assign again.
`plan_fabrication(harness)` builds a fresh `FabricationPlan` from assigned IDs.
`plan.labels_for_segment(segment)` returns its run IDs in endpoint order.
`plan.disconnect_pins(label)` returns each cavity and its conductor, CAN rail or drain.

The Python API writes a sidecar by default when given a path. Use `persist=False` for preview, or pass
`None` as the path to work entirely in memory. Duplicate fingerprints and colliding IDs are rejected.
Sidecar writes use atomic replacement.

### Connectivity queries

Use `graph = harness.resolve()` after editing wiring. `graph.net_members(pin)` returns reachable
endpoints including the start. `graph.path_between(a, b)` returns a shortest tuple of segments,
an empty tuple for the same node, or `None` when unreachable. Both queries accept `exclude=[wire]`
and `stop_at=[terminal]`. Boundaries are included in results and stop further traversal.
Disconnects preserve continuity. CAN queries keep high and low rails separate and use logical
bus stubs. Use the fabrication plan for physical cables and routed lengths.

### Stable identities and parallel wires

Use `Device("Display name", stable_id="source")` to keep wire IDs across component renames.
For an existing instance wired directly, use its previous label as the stable ID and check the registry
before saving. Loome expands class defaults into individual runs when their endpoints identify a unique pairing.
An instance connection overrides its pin’s class wiring. For unrelated classes with several possible
pairings, or a shield template shared across several physical cables, wire the instances explicitly.
Validation reports `ambiguous-class-wiring` before the registry can be updated.

Give parallel conductors distinct names and select the conductor at a disconnect.

```python
(a >> b).conductor_id("primary")
a.connect(b, conductor_id="backup")
mate = Disconnect("D", max_pins=1)
mate.between(a, b, conductor_id="backup")
```

The netlist includes `stable_id` for components and `conductor_id` for segments. These keys
identify the wiring independently of printed markings. Adding a conductor ID changes its registry
fingerprint. Optional `max_pins` limits the count of occupied slots, including shield drains.
Numbered and named slots each count once. Duplicate cavity declarations raise an error,
including inherited duplicates and aliases such as `1` and `"1"`.

### Installed N14EV wing labels

The Axis and G3X registries each include the entire harness. Run the two examples with `--check-wire-ids`
and run `uv run pytest tests/test_as_built.py` before accepting changes to either registry.
The fixtures record the wing endpoints, disconnect pin assignments and split-wire directions independently.
Review changes against the installed harness before updating these fixtures.

| Connection | Installed label |
|---|---|
| Left Wing Root pin 5 to pitot signal | `AD22W18B` |
| Left landing light ground | `LGHT14B18` |
| Right landing light ground | `LGHT14B19` |
| OAT probe cable | Unlabeled. `AD22SH20` is the tracking ID. |

Use `Shield(marked=False)` for an unmarked cable. The cut list and termination report retain tracking IDs
and leave the printable `label` blank. The schematic identifies the cable as unlabeled.

### `loome render <spec>`

Whole-harness schematics include a **Terminal wiring** section for terminal and splice connections
that have no visible pin row. Each side of a disconnect has its own routed length and builder control.
Per-component drawings keep their pin-centered layout.

| Flag | Default | Description |
|------|---------|-------------|
| `-o / --output` | `out.svg` | Output SVG path |
| `--no-color` | off | Render wires in monochrome |
| `--show-unconnected` | off | Include unconnected pins |
| `--builder` | off | Add builder-mode wire toggles, progress, and JSON import/export |
| `--write-wire-ids` | off | Update `<spec>.wires.yaml` with generated wire IDs |
| `--check-wire-ids` | off | Fail if generated wire IDs would update `<spec>.wires.yaml` |

When `-o` points to a directory, `render` writes one SVG per component. In builder mode it also writes `index.html` with
component navigation and a searchable checklist. Every physical run can be toggled from the checklist, including
wires hidden from the drawing. Disconnect sides have separate checkboxes. The browser saves progress locally.
Use **Export progress** to save `<spec>.progress.json`. **Import progress** merges completed runs for a matching
plan. Older builder YAML files contain wire identities and cannot restore side-specific progress.
When a shield spans several device pairs, builder keys now identify each pair independently of
declaration order. The builder can read saved or exported progress from the earlier positional
keys only when the complete prior plan matches and every key is recognized.
Builder plans now include conductor-to-cavity assignments. A pin swap changes the plan key.
Older progress lacks cable pinouts, so the builder leaves cables crossing disconnects unchecked
and prompts you to recheck them if they were marked complete. Other matching runs carry over.

### `loome bundle <spec>`

Renders the physical bundle topology as SVG with breakout nodes, trunk lengths and connector stubs.
Attachment rows use the routed length and ID on that side of a disconnect. Unmarked cables are
shown as unlabeled. CAN schematic rows follow the bound high and low pins even with custom signal names.
Each adjacent CAN pair crossing a disconnect has its own shield drain.

| Flag | Default | Description |
|------|---------|-------------|
| `-o / --output` | `bundle.svg` | Output SVG path (stem is reused per bundle) |
| `--name` | all | Render only the named bundle |
| `--sections` | off | Append a dimensioned schedule of trunk sections to each SVG |
| `--write-wire-ids` | off | Update `<spec>.wires.yaml` with generated wire IDs |
| `--check-wire-ids` | off | Fail if generated wire IDs would update `<spec>.wires.yaml` |

### Connector face diagrams

```bash
loome faces examples/connector_faces.py --name D1 -o pair.svg
loome faces examples/connector_faces.py --name Panel.J1 --format json
```

The [fictional example](examples/connector_faces.py) shows a plug and receptacle with staggered
positions, including an unused cavity and a reserved one. Omit `--name` to include all declared
faces. Existing connectors without geometry are skipped. Use a disconnect ID or
`component label.connector slot` to select one.

![Key-up views of a fictional plug and receptacle](docs/connector-faces.svg)

Define positions looking into the **mating face with the key up**. Relative coordinates
increase to the right and down. Fractional coordinates allow offset rows or circular patterns.
Small connectors show both views side by side. Wide connectors stack the wire-entry
view below the mating face so both fit without horizontal scrolling.
The wire-entry drawing mirrors the horizontal coordinates while keeping the key at the top.
The outline and key are schematic. Loome uses the geometry you supply and does not verify it
against a manufacturer's drawing.

```python
from loome import Cavity, ConnectorFace, Disconnect, MatingPair

plug = ConnectorFace("Panel plug", (
    Cavity(1, 0, 0),
    Cavity(2, 1, 0),
    Cavity(3, 0.5, 1, reserved=True),
), part_number="DEMO-P3", contact="Socket")
mate = plug.mate("Remote receptacle", part_number="DEMO-R3", contact="Pin")
joint = Disconnect("D1", mating=MatingPair(plug, mate, first_sides={1: "A", 2: "B"}))
```

- `first_sides` identifies which physical run suffix belongs to the first housing at each
  occupied cavity. In this example the plug receives side A at 1 and side B at 2. Include
  drain cavities, including automatically allocated drains. Use the same side for all
  conductors and the drain of a split cable.
- `mate()` preserves cavity numbers and reserved positions and gives the second half its
  own contact type. For mixed contacts set `Cavity(..., contact="...")` on each relevant
  half. You can define the second face explicitly with matching mirrored coordinates.
  The contact column describes hardware type, including the type accepted at an empty slot.
- On an equipment `Connector` subclass, set `face = ConnectorFace(...)` using the equipment's
  own mating view. On a `Component`, `face` describes just the direct pins. Select it by
  component label alone. A face must include every declared pin. Unwired positions default to
  unused, and wiring a reserved cavity raises a validation error.
- `build_faces(harness, name=None)` returns `FaceSheet` records with `FacePosition` entries.
  JSON uses mating coordinates and separates printable `markings` from `notes` such as
  `unmarked`. A tracking-only cable ID stays out of the drawing and the face JSON.
- Changing an assigned disconnect half, housing part number or contact changes the revision
  comparison and builder plan key. Legacy progress without housing assignments cannot be
  migrated automatically for these pairs.

#### N14EV Axis equipment drawings

Run `loome faces examples/n14ev_axis/avionics_harness.py --check-wire-ids -o axis-faces.svg`.
The mating view looks at the **unit**. For D-subs rotate the wide edge up, including
the inverted GMU 11. The opposite view is mirrored. CAN ports with only a schematic
stub have unused cavities. No wing housing, contact or part number is inferred.

| Unit | Drawing used for numbering and orientation |
| --- | --- |
| GDU 116, GEA 24, GSA 28, GAD 27 | Garmin AXIS 190-03123-20 rev 1, figs A-4–7, A-16–19, A-22–24 |
| GSU 25 | Garmin G3X 190-01115-01 rev AQ, figs 26-25–26 |
| G5, GMC 507, GMU 11 | Garmin G5 installation manual, figs 5-1, C-3 and D-2. See also AXIS tables A-49 and A-78 for pin functions. |
| GDL 51R | Garmin GDL 5XR installation manual, figs 4-3 and 4-4 |
| GCO 14, GTR 205xR | AXIS figs A-36 and A-38. GTR serial TX/RX/ground now use 5/46/26 per AXIS table A-133 and GTR table 5-2. Pin 35 is used for the COM2 strap in the AXIS interconnect. |
| GTX 45R | Garmin GTX 35R/45R installation manual rev 3, tables 5-1 and 5-2 and adjacent rear views |
| ACK E-04 | [Section 6, figs 11–13](https://www.ackavionics.com/wp-content/uploads/2018/03/E-04_REV_1.8_SINGLE_PAGE.pdf#page=8). The unit mating view matches the cable jack solder cups with the wide tab rotated up. |

### What crosses each trunk section?

```bash
loome trunks examples/partial_routing.py --details
loome trunks examples/partial_routing.py --format csv -o sections.csv
loome bundle examples/partial_routing.py --name Main --sections -o main.svg
```

![Demo bundle with two wires and one cable through the panel opening](docs/trunk-demo.svg)

The demo has two individual wires and one cable between `panel` and `fork`. Only the
`SENSE` wire continues to `side`. Its path is known even though the distance is unmeasured.
Add `passthrough="Panel opening"` to a child breakout to name the opening between it and its
parent. It describes that section only. Split the path at a new breakout for another opening.

`trunks` counts each physical run once per section in either direction. It counts an entire
cable once, including a CAN hop or a shielded pair with a drain. Runs between attachments
at the same breakout cross no section. Counts exclude runs without a path. Use `routes --unresolved`
to investigate gaps. Bundle names must be unique and breakout names unique within each bundle.

Use `--details` for tracking IDs. Use the cut list's printable labels for marking.
CSV has one row per section. JSON also lists unrouted IDs and runs at a single breakout.
In Python, `build_trunks(harness)` returns a `TrunkReport` with one `TrunkSection` per edge.

#### Optional diameter estimates

Supply the actual outside diameters of insulated wires and jacketed cables in millimeters.
The [fictional demo](examples/partial_routing.py) uses these illustrative values.

```python
from loome import BundleSizing, Harness

harness = Harness("Example", bundle_sizing=BundleSizing(
    diameters_mm={"FEED": 2, "DATA": 4, "SENSE": 1.5},
    packing_fraction=0.7,
))
```

An exact run ID such as `FEEDA` takes precedence over its base ID `FEED`. If any diameter
is missing, Loome lists the missing IDs and leaves the estimate blank. A single run uses
its supplied diameter. For several runs, the area estimate is
`sqrt(sum(diameter_mm ** 2) / packing_fraction)`. The fraction is the assumed share of
the bundle cross section occupied by the wires and cables, greater than zero and at most one.
This estimate excludes wrapping, connector clearance and the arrangement of individual
conductors. It cannot establish whether a bundle fits through an opening.

### `loome bom <spec>`

Emits a bill of materials: wires (by gauge and color), connectors, and terminals.

| Flag | Default | Description |
|------|---------|-------------|
| `-o / --output` | stdout | Output file |
| `--format` | `md` | `md`, `csv` or `json` |
| `--write-wire-ids` | off | Update `<spec>.wires.yaml` with generated wire IDs |
| `--check-wire-ids` | off | Fail if generated wire IDs would update `<spec>.wires.yaml` |

### `loome fuses <spec>`

Emits a fuse/circuit-breaker schedule listing what each protective device feeds.

| Flag | Default | Description |
|------|---------|-------------|
| `-o / --output` | stdout | Output file |
| `--format` | `md` | `md`, `csv` or `json` |
| `--write-wire-ids` | off | Update `<spec>.wires.yaml` with generated wire IDs |
| `--check-wire-ids` | off | Fail if generated wire IDs would update `<spec>.wires.yaml` |

A fuse or circuit breaker is the protected output. Connect upstream wiring to its separate
`.supply` terminal. Connection direction has no significance.

```python
rail = BusBar("Main")
feed = Fuse("F1", amps=5)
rail >> feed.supply
feed >> radio.power
```

Existing specs can omit the supply connection. A bus bar connected directly to the device
is downstream. The schedule follows jumpers, splices and distribution bars and stops at other
terminal symbols. JSON includes `supply_wire_ids` and `output_wire_ids`. The singular wire and
length fields are null when there is no unique output wire. Validation flags multiple wires at
a supply, joined protected outputs and wiring around a protective device.

### `loome validate <spec>`

Checks bundle topology, duplicate component labels, active pin numbers, scoped terminal IDs,
disconnected terminals, wire colors, CAN device membership, routes and termination placement.
Missing termination hooks now produce validation diagnostics. Loome recognizes marked CAN adapters
and active straps created by `can_terminate()`. It cannot infer termination from arbitrary manually
wired pins. Successful validation does not establish electrical suitability.

Use `--format json` for diagnostic codes, severity and messages. The optional `source` object
holds a path and line number when available for spec failures, invalid colors, missing disconnect
connections and duplicate identities. Any diagnostic gives a nonzero exit status and prevents `validate --write-wire-ids` from updating the registry.

Both N14EV examples document incomplete routes explicitly. To acknowledge a missing attachment,
call `harness.acknowledge_can_topology(connector, bus=bus, reason="Routing pending")`. Omit `bus`
only for a connector intentionally excluded from all CAN lines. Acknowledgments apply to the specified
gap and leave termination and route errors visible. Run `validate --include-acknowledged` to audit
all current gaps and their reasons. The library equivalent is `validate(harness, include_acknowledged=True)`.

Supports `--write-wire-ids` and `--check-wire-ids`.

---

### Routing coverage

Start with the [partial routing demo](examples/partial_routing.py). It has two bundles, a
disconnect, a shielded pair and two missing measurements.

```bash
loome routes examples/partial_routing.py
loome routes examples/partial_routing.py --unresolved --format csv -o measurements.csv
loome routes examples/partial_routing.py --run SENSE
loome routes examples/partial_routing.py --details
```

The overview groups missing measurements and attachments by the runs they affect.
In the demo, measuring from `tip` to `Remote` supplies the missing length for both `FEEDB`
and `DATAB`. A separate table compares the routed distance with the cut length after
allowances and rounding.

Use `--run SENSE` to see the path step by step. The start and end legs connect the endpoints
to the bundle. Trunk sections connect breakouts. The missing measurement is the section
from `fork` to `side`. Use `--details` for all paths or `--unresolved --details` for pending paths.
The two
sides of a disconnect resolve independently. A cable counts once per side. Use its tracking ID
with `--run`, even if the printable `label` is blank. For a cable the endpoint shown can be a
representative conductor. See `terminations` for all pins.

CSV and JSON distinguish `unattached` (both ends), `missing_from`, `missing_to`,
`different_bundles`, `unmeasured` and `resolved`. A disconnect needs an attachment in the
bundle of the device on that side. The summary counts all selected runs before `--unresolved`
filters the rows. Missing measurements appear as `unmeasured` in traces, blank length cells in CSV and
`null` in JSON. Section lengths follow the breakout sequence, with `?` for an unknown CSV section.

### Fabrication worksheets, checks and labels

Open the [sample worksheet](docs/fabrication-demo.html) locally in a browser, or generate one
from a trusted spec. The fictional [connector demo](examples/connector_faces.py) has two bundles
and a disconnect with a mix of A and B ends on each half.

```bash
loome worksheet examples/connector_faces.py --isolation -o worksheet.html
loome worksheet examples/partial_routing.py --bundle Main -o main.html
loome checks examples/connector_faces.py --bundle Panel --kind continuity -o panel.csv
loome labels examples/connector_faces.py --bundle Panel --format rhino
loome labels examples/connector_faces.py --run RETURNB --copies 1 --format html -o reprint.html
```

All three commands default to the whole harness. Use `--bundle` for runs with a path in one
bundle, including unmeasured paths. Repeat `--run` for exact tracking IDs, including the side
suffix. A run outside the selected bundle is an error. Check `routes` for missing attachments.
Use `--check-wire-ids` with a saved registry to catch drift before preparing work.

**Worksheet.** Placed fuses and breakers include their block and position in the worksheet,
checks and termination schedule. The offline HTML shows cuts, markings, shared sections, terminations, junctions,
checks and available connector drawings. Full connector views can show surrounding runs for
context. Pending lengths disable the cut checkbox. Tracking IDs remain visible for unmarked
cables. Record results, values with units and notes, then use Print / PDF for a paper copy.
The browser attempts to save progress locally. Use **Export record** before moving or closing
the file. The JSON includes the plan ID, cuts, pins, checks with results, and form fields.
Import restores the fields only for a matching worksheet. Changing the selection, plan or
worksheet layout can invalidate a previous record. Records are separate from the builder and
wire registry.

**Checks.** CSV is the default. Use `--format json` for structured records. Filter with
`--kind continuity`, `--kind review` or `--kind isolation`. Continuity rows follow individual
conductors to their physical endpoints, including disconnect cavities and CAN rails. Shield
drains and uncertain endpoints need manual review. Isolation candidates pair selected pins
on the same equipment connector (or component for direct pins) on different modeled nets.
They can be numerous, so worksheets include them only with `--isolation`. These lists describe
the wiring model. Confirm test boundaries and acceptance criteria separately. In Python,
use `build_checks(select_work(harness, bundle="Panel"))` after assigning IDs.

**Labels.** CSV and JSON queue one row per printable marking with `label` and `copies`.
Blank markings are skipped. Two copies per marking are the default. Use `--copies 1` for
a single end. HTML uses one page per copy, defaulting to `--width-mm 35 --height-mm 9`.
Match the stock size, disable browser headers and footers, print at 100% and verify a sample.

For the Rhino 4200, `--format rhino` produces a manual entry plan using
[DYMO serialization](https://download.dymo.com/UserManuals/Rhino/R4200_UG_en-US.pdf#page=13).
Enter the first marking in each group, then use the indicated character and increment count
for a series. Compare the preview and set the copy count on the labeler. Only consecutive
single-character changes are grouped. Gaps and rollovers start a new entry. Loome does
not send jobs to the printer.

### Fabrication and comparison reports

```bash
loome cut-list my_harness.py -o cuts.csv
loome terminations my_harness.py --format json -o terminations.json
loome netlist my_harness.py -o netlist.json
loome diff old.py new.py -o changes.json
```

- `cut-list` and `terminations` accept `--format csv` (default) or `--format json`. The former emits one
  row per physical run, the latter one per termination, including unused pins and local connections.
  CAN terminations include the disconnect and cavity for each rail on each adjacent hop.
  Local grounds stay out of physical runs even inside a shield.
  Use the `label` column for printing. A blank or null length is unresolved. Lengths include routed legs
  and trunk distances. Manufacturing allowances default to zero. CAN trunk distances remain available separately.
- `netlist` exports versioned JSON with component, connector, pin, splice, terminal, segment, disconnect,
  CAN, bundle and run records. Entity keys are local to the export.
- `diff` compares physical run IDs across two trusted specs, reporting additions, removals and changed fields
  as JSON. The `disconnect_pins` field includes the conductor so the diff detects pin swaps within a cable.
  Keep each revision with its own registry for a meaningful comparison. The command is read-only.

### Cut lengths

```python
from loome import Harness, LengthPolicy

harness = Harness("Panel", length_unit="in", length_policy=LengthPolicy(
    unit="mm", slack_percent=5, extra_per_end=10, minimum=80, round_up=5,
))
```

Each physical run is converted from the harness unit to the cut unit (`mm`, `cm`, `m`, `in` or `ft`).
Loome adds percentage slack, adds a fixed allowance at both ends, applies the minimum, then rounds up
to the requested increment. Fixed amounts are in the cut unit. Each disconnect side gets its own allowance.
A cable gets one allowance regardless of conductor count. Unresolved lengths stay unknown.

BOM totals, cut lists, builder entries and netlist runs use cut lengths. Schematic dimensions, bundle geometry,
fuse schedules and netlist segments retain routed lengths in the original unit.

## Defining components

A component is a Python class that subclasses `Component`. Connectors are inner classes subclassing `Connector`, and pins are class attributes created with `Pin(number, signal_name)`.

```python
from loome import Component, Connector, Pin

class MyECU(Component):
    class J1(Connector):
        power  = Pin(1, "Power In")
        ground = Pin(2, "Ground")

    class J2(Connector):
        rs232_tx = Pin(3, "RS-232 TX")
        rs232_rx = Pin(4, "RS-232 RX")
```

Pin numbers can be integers or strings (useful for wire-color-coded devices like OAT probes):

```python
class OATProbe(Component):
    power = Pin("WHT", "OAT Probe Power")
    sense = Pin("BLU", "OAT Probe Sense")
    low   = Pin("ORN", "OAT Probe Low")
```

Components are instantiated with a display label:

```python
ecu   = MyECU("Engine ECU")
probe = OATProbe("OAT Probe")
```

### Composite port types

Pre-built port descriptors handle common multi-wire interfaces and auto-wire shared bus lines:

```python
from loome import Component, Connector, Pin, CanBus, RS232, GPIO, DifferentialPair, HSDB

class Sensor(Component):
    class J1(Connector):
        can    = CanBus(1, 2)                        # CAN High pin 1, Low pin 2
        serial = RS232(5, 4, 6, name="RS-232 1")     # TX, RX, GND
        pos    = GPIO(7, 8, 9, name="Position")      # +, signal, GND (shielded)
        diff   = DifferentialPair(10, 11, name="RS-485/422 1") # A/B in one shield
        hsdb   = HSDB(12, 13, 14, 15)                # TX A/B, RX A/B (one shield)
```

`DifferentialPair` connects A↔A and B↔B. `RS232` and `HSDB` instances cross-wire TX to RX automatically:
`device_a.J1.serial.connect(device_b.J1.serial)`.
Port connections can use the same fluent modifiers as pin wires:
`(device_a.J1.serial >> device_b.J1.serial).gauge(22).color("W").system("COM")`.

A port builder's `.notes("...")` annotates its primary conductor. Pass `pin=` to target a connected
pin at either end, or use `.notes_all()` to annotate every remaining conductor. Later notes replace earlier ones
on the selected conductor.

```python
link = (device_a.J1.serial >> device_b.J1.serial).ground(False)
link.notes_all("Serial data").notes("Transmit", pin=device_a.J1.serial.tx)
```

### Switches (built-in)

```python
from loome import SPST, SPDT, DPST, DPDT

sw = SPST("Master Switch")           # pins: com, no
sw = SPDT("Fuel Selector")           # pins: com, no, nc
sw = DPST("Dual Master", momentary=True)  # pins: com1, no1, com2, no2
sw = DPDT("Crossfeed")               # pins: com1, no1, nc1, com2, no2, nc2
```

### Configuration-dependent wiring

Override `__init__` to apply wiring that depends on instantiation arguments:

```python
from loome.constants import Axis

class Servo(Component):
    def __init__(self, name: str, axis: Axis | None = None):
        super().__init__(name)
        if axis == Axis.PITCH:
            self.J1[5].connect(self.J1[8])   # strap ID pins

    class J1(Connector):
        id_strap_1 = Pin(5, "ID Strap 1")
        id_strap_4 = Pin(8, "ID Strap 4")

pitch_servo = Servo("Pitch Servo", axis=Axis.PITCH)
```

---

## Defining a harness

A harness spec is a plain `.py` file. The CLI `exec()`s it and looks for a module-level variable named `harness`.

### Wiring

Wires connect pins and terminals using `>>` (operator) or `.connect()` (method):

```python
# Operator style — returns a WireBuilder for optional chaining
pin_a >> pin_b
(pin_a >> pin_b).gauge(20).color("R").wire_id("W1").notes("check polarity")

# Method style — returns a WireSegment directly
pin_a.connect(pin_b, wire_id="W1", gauge=22, color="R")
```

Wire colors: `"R"` red, `"W"` white, `"B"` / `"N"` black, `"BL"` blue, `"OR"` orange, `"Y"` yellow, `"GN"` green, `"GR"` gray, `"PK"` pink, `"VT"` violet, `""` auto.

Default gauge is 22 AWG.

### Terminals

Terminals are the endpoints for wires that don't go to another connector pin.

```python
from loome import GroundSymbol, OffPageReference, Fuse, CircuitBreaker, BusBar

gnd     = GroundSymbol("GND")                  # chassis ground (filled triangle)
local   = GroundSymbol("local", style="open")  # signal/local ground (open triangle)
ext_ref = OffPageReference("EXT1", label="To Avionics Bus")  # off-page chevron
fuse    = Fuse("F1", amps=5)
cb      = CircuitBreaker("CB1", amps=10)
bus     = BusBar("BATT_BUS", label="Battery Bus")
```

Terminals are wire **endpoints** — connect to them from a pin, splice node, or another terminal:

```python
pin >> gnd
pin >> fuse
splice >> pin
bus >> fuse
```

### Splice nodes

A splice node fans one wire out to many destinations:

```python
from loome import SpliceNode

sp = SpliceNode("SP1", label="Power Splice")
source_pin >> fuse
fuse >> sp
sp >> load_a.J1.power
sp >> load_b.J1.power
sp >> load_c.J1.power
```

### Fuse blocks and circuit-breaker bus bars

```python
from loome import CBBusBar, CircuitBreaker, Fuse, FuseBlock

# Declarative subclass (preferred for named blocks)
class AvionicsBlock(FuseBlock):
    PFD   = Fuse("PFD",   amps=5)
    MFD   = Fuse("MFD",   amps=5)
    COMM1 = Fuse("COMM1", amps=7.5)

fb = AvionicsBlock()
bus >> fb.PFD   # connect bus to each fuse

# Circuit-breaker bus bars use the same declarative pattern.
class MainBus(CBBusBar):
    LANDING = CircuitBreaker("Landing Lights", amps=10)
    PITOT   = CircuitBreaker("Pitot Heat", amps=15)

main_bus = MainBus()
main_bus.LANDING >> landing_light.J1.power
```

### Shields

```python
from loome import Shield

with Shield(drain=gnd, drain_remote=local) as oat_shield:
    sensor.J1.high.connect(ecu.J2.sense_high)
    sensor.J1.low.connect(ecu.J2.sense_low)
```

A screening shield gets a manual bonding and floating-end check. When a shield
intentionally carries a return current, use `return_path=True` with two distinct
pins. This adds electrical continuity and termination records for the shield without
adding a core, a cut or a label. A split cable gets a check on each side of the
drain cavity. The [FlyLEDs Essentials manual, page 2](https://flyleds.com/wp-content/uploads/2024/10/Essentials-3-System-Installation-June24.pdf#page=2)
describes the wing position-light return used on N14EV. The tail shield remains a screen.

```python
with Shield(drain=controller.left_shield, drain_remote=light.position_neg, return_path=True):
    controller.left_strobe_neg >> light.strobe_neg
    controller.left_strobe_pos >> light.strobe_pos
    controller.left_position_pos >> light.position_pos
```

By default the fabrication plan separates conductors by component pair. For a single
cable that fans out at the end, use `Shield(single_cable=True)`. Put the conductor that
defines the common route first. Its endpoints determine the reported path and length.
Allow for the individual tails when planning cuts. The termination schedule and checks
retain each conductor's actual endpoints. See the [Axis ELT](examples/n14ev_axis/avionics_harness.py).
The ACK E-04 DIN now exposes `aircraft_power`, `test`, `ground` and `gps_rx` in pin order.
The remote control uses a separate interface.

### CAN bus lines

```python
from loome import CanBusLine

CanBusLine(
    name="CAN Bus",
    devices=[device_a.J1, device_b.J1, device_c.J1],  # ordered along bus
)
```

### Physical bundle topology

Bundles let loome compute wire lengths from a topology tree of breakout points:

```python
from loome import Bundle

main      = Bundle("Main Run")
firewall  = main.breakout("firewall")
mid_cabin = main.breakout("mid-cabin", after=firewall, length=36)  # 36 in trunk
tail      = main.breakout("tail",      after=mid_cabin, length=24)

firewall.attach(ecu.J1,    leg_length=4)   # 4 in stub from trunk to connector
firewall.attach(gnd,       leg_length=2)
mid_cabin.attach(device.J1, leg_length=6)
tail.attach(sensor.J1,    leg_length=3)
```

To sketch before measuring, pass `length=None` for a trunk section or `leg_length=None`
for an attachment. A numeric zero is a known dimension. Omitting a breakout length still
defaults to zero for compatibility. Only runs traversing a missing dimension lose their
length. Validation reports unmeasured sections and legs as warnings.

Use `resolve_route(harness, start, end)` for an individual physical path or
`assignment.plan.routes[run_id]` for the corresponding `Route` in the fabrication plan.
Its `breakouts` and `sections` give the ordered path, and `length` is in the harness unit.
The cut list applies the length policy separately.

### Harness object

```python
harness = Harness("My Harness", length_unit="in")
```

`Harness` auto-detects all components, splices, terminals, shields, bundles, and CAN bus lines defined in the spec's module namespace — no need to register them manually.

---

## Built-in component library

Loome ships Garmin avionics definitions under `loome.components`:

```python
from loome.components.garmin import (
    GAD27, GAD29C, GDU460, GEA24, GMC507, GMU11,
    GSA28, GSU25, GTR20, GTX45R, GDL51R, GMA245, GTP59, G5, GAP2620,
)
from loome.components.gtn650 import GTN650Xi
from loome.components import RayAllanTrim, Stick, LEMO, TRS
```

---

## Imports reference

Everything needed for a spec file is importable from the top-level `loome` package:

```python
from loome import (
    # Core
    Component, Connector, Pin, WireColor,
    # Terminals
    GroundSymbol, OffPageReference, Fuse, FuseBlock,
    CircuitBreaker, CBBusBar, BusBar, SpliceNode, Terminal,
    # Composite ports
    CanBus, RS232, GPIO, ARINC429, DifferentialPair, HSDB, Thermocouple,
    # Shields
    Shield, ShieldGroup,
    # Topology
    Bundle, Breakout, CanBusLine,
    # Harness
    Harness,
    # Switches
    SPST, SPDT, DPST, DPDT,
)
```
