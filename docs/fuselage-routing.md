# N14EV fuselage measurement guide

Start with a copy of the [Axis worksheet](n14ev-axis-fuselage.csv) or
[G3X worksheet](n14ev-g3x-fuselage.csv). Each covers the 22 fuselage runs that meet the five
wing disconnects. Fuselage-only runs are outside this first survey. These are planning
snapshots of the specs at `a5988ce`. No dimensions have been measured or inferred.

## First measurement session

Start with **Left Wing Root pin 5**. The fuselage portion is `AD22W18A` and the installed
wing portion is `AD22W18B`. Use the endpoint to identify the side. At Right Wing Root A
pin 1, for example, the fuselage run is `FCTL22W06B`.

1. Sketch the intended path from the disconnect to the equipment connector. Name each
   point where the bundle branches. Record the physical reference for each measurement
   so the next measurement starts where the last ended.
2. Measure along the proposed path. Record the leg from the disconnect to the first
   branch and the leg from the last branch to the equipment separately.
3. Give each shared section a short ID. Record its length once in the table below and
   enter the ordered section IDs on every worksheet row that follows that path.
4. Sum the two legs and the shared sections to get the routed length. Keep any additional
   fabrication allowance separate. Leave unknowns blank. Only enter zero for a known
   zero. Check an end-to-end measurement before using the route as a template.
5. Try the left fuel sender next. It also reaches J244. Check which sections the two
   runs actually share before reusing any measurements.

| Section ID | From reference | To reference | Measured inches | Notes |
|---|---|---|---|---|
| S01 | | | | |
| S02 | | | | |
| S03 | | | | |

## Reading the worksheet

Each cable has one row. The endpoint can be a representative pin. The cavity list includes
drains and does not specify individual conductor assignments. Use the termination and disconnect
reports for pin mapping. Identify the actual terminal location for generic ground and fuse
labels before measuring. These worksheets are neither cut lists nor pinout verification records.

Use only **Printable marking** for labels. Leave the OAT cable unmarked. Its tracking ID
is for records only. Keep the two variants separate. In particular the fuel sender IDs and
drain coverage differ between the models. Check the installed connector before relying on either
model for those positions.

Loome already supports [bundle trees](../README.md#physical-bundle-topology).
A measured shared section corresponds to a breakout-to-breakout length, and each end leg
corresponds to an attachment. Use `length=None` or `leg_length=None` for unmeasured sections.
The [routing report](../README.md#routing-coverage) lists the measurements still needed.
