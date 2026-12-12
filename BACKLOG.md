# Backlog

## Resume here

Use this file as the persistent work list. Start with the first actionable unchecked item under
Immediate priorities. Check the working tree and recent commits for partial work. Update this list
with each completed change, including remaining scope and the tests that demonstrate completion.
Keep installed N14EV constraints in [AGENTS.md](AGENTS.md) in force across every milestone.

## Completed review work

- [x] Introduce the resolved connectivity graph and shared fabrication plan. Cover overrides,
  disconnect retries, optional grounds, shield drains and CAN lengths in `test_effective_wiring.py`
  and `test_resolution.py`.
- [x] Validate IDs before atomic registry writes and preserve installed wing labels, orientation and
  disconnect positions. See `test_identity_safety.py` and `test_as_built.py`.
- [x] Isolate spec imports and DSL contexts. Check render filename collisions before writing.
- [x] Add structured diagnostics for topology, duplicate components, active pins and terminal IDs.
- [x] Make every physical run reachable via the builder checklist. Export and import progress separately.
- [x] Deliver JSON netlists, BOMs and fuse schedules, cut lists, termination reports and revision comparisons.
  See `test_exports.py`, `test_terminations.py`, `test_revisions.py` and `test_cli.py`.


## Immediate priorities

- [ ] **Extend semantic validation** — add unsupported wire colors, protection boundaries, CAN termination
  counts and source locations. Preserve structured diagnostic codes and add targeted acknowledgments with reasons.

- [ ] **Clean complex-example validation** — make the `n14ev_axis` and `n14ev_g3x` examples pass
  `loome validate`, or explicitly model/suppress intentionally incomplete topology. They currently
  produce warnings for unattached CAN devices and CAN-capable connectors omitted from their
  `CanBusLine`, which makes it harder to use them as authoritative end-to-end fixtures.

## Low effort

- [ ] Add optional `max_pins` to a disconnect's init

- [ ] **Explicit splice/junction DSL** — connections such as
  `power_1 >> power_2` intentionally render as a connector-adjacent splice, but read like a
  pin-to-pin jumper in the spec. Add an explicit helper such as
  `splice(power_1, power_2) >> fuse` (or an equivalent fluent API) that preserves the current
  schematic/BOM topology while making the physical junction and shared feed unambiguous. It
  should support more than two endpoints, conductor-wide modifiers such as gauge/color/system,
  and an optional label; document when to use it instead of a named `SpliceNode`.

- [ ] **Switch schematic symbols** — `SPST`, `SPDT`, `DPST`, `DPDT` all default to
  `render=False` and have no SVG symbol. Adding simple line-art symbols (single-pole
  arc, double-pole arc) would let users put `render=True` and see switch positions in
  the schematic.

- [ ] **PDF export** — `cairosvg` converts SVG → PDF in one call; very low effort once SVG output
  is solid.

- [ ] **`SDSECU` incomplete pin numbers** — `tach` and `fuel_flow` pins use placeholder numbers
  `"TBD1"` / `"TBD2"`. Look up the actual SDS ECU wiring diagram and replace with real pin
  identifiers.

- [ ] **`BusBar` schematic symbol** — `BusBar` currently renders as a small filled rectangle
  (`primitives.py`). Should instead draw a labeled horizontal bar with tap-point markers,
  matching its role as a shared power rail.

- [ ] **`PortBuilder.notes()` semantics** — `PortBuilder.gauge()`, `.color()`, and `.system()`
  now apply to every conductor created by a port connection, but `.notes()` still annotates
  only the primary segment. Decide whether notes should apply to all conductors by default,
  or add an explicit per-conductor note API.

## Medium effort

- [ ] **CAN bus rendering** — data-model support is in place: `CanBusLine` captures device
  ordering, `Harness.resolved_length()` returns per-stub lengths for CAN pins, and
  `CanBusLine.stub_lengths_for()` exposes the two-neighbor lengths on intermediate taps.
  What's still missing is the renderer treatment: instead of every can pin stubbing to a
  shared off-page reference, draw a horizontal bus track with each device tapping off it in
  order, plus markers for the terminator devices at either end. layout is the bulk of the
  remaining work; the renderer already has all the length data it needs.

- [ ] Support multi-pin on the right hand side (e.g. GTR20 -> GMA245)

- [ ] **FuseBlock / CB-bank topology rendering** — the `FuseBlock` and `CircuitBreakerBank`
  data types exist and are consumed by the fuse schedule, but the bundle-layout view
  still attaches each `Fuse` / `CircuitBreaker` individually. Teach `renderers/bundle.py`
  to attach a block or bank to a breakout as a single unit and draw the member fuses/CBs
  inside it, respecting `positions`. Groups that aren't attached fall back to the current
  per-fuse behavior.

- [ ] **Terminal-to-terminal schematic rendering** — terminal endpoints can now be wired directly
  (`bus >> fuse`, `fuse >> splice`) and are included in BOM/segments, but schematic rendering
  still needs an explicit design for terminal-only wires that are not anchored by a pin row.
  Bus/fuse feed chains should render visibly instead of existing only as metadata.

- [ ] **Export compatibility** — document JSON schemas, versioning and migration policy for downstream tools.

- [ ] **Part metadata and richer BOM rows** — let components, connectors, terminals, pins, and
  disconnects carry optional manufacturer part numbers, connector housing references, contact
  part numbers, backshells, seals, and quantities. The BOM can then move from wire inventory
  toward an orderable build list.

- [ ] **Label printing** — add printable layouts and label-stock configuration using the cut list's printable label field.

- [ ] **Configurable length policies** — support bundle- or harness-level allowances such as service
  loops, branch slack, minimum cut length, and unit conversion/rounding rules so displayed lengths
  and BOM totals match real shop practices.

## Internal cleanup

- [ ] **Resolution follow-up** — keep moving callers onto the resolved graph and fabrication plan. Expand
  multi-instance class wiring into individual physical runs where the physical pairing is unambiguous.
  Add stable endpoint identities independent of display names and an explicit parallel-conductor identifier.
- [ ] **Spec loader follow-up** — add a subprocess mode for isolating trusted specs with process-global side effects.

- [x] Publish test coverage in the CI job summary and log missing lines.
- [ ] **Invariant testing** — extend focused invariants for
  wire-ID uniqueness, BOM/builder/netlist parity, endpoint-direction independence, declaration-order
  independence, class-vs-instance wiring, and isolation of mutable state across component/container
  instances.

- [ ] **Split oversized modules** — `bom.py`, `renderers/wires.py`, `renderers/svg.py`,
  `disconnects.py`, and `ports.py` each carry several responsibilities. Break them into smaller
  collector, model, layout, and formatting helpers so future changes have narrower blast radius.

- [ ] **Extract CLI command bodies** — move `loome` command behavior into testable functions that return
  structured results/status instead of printing and exiting directly. Keep the argparse layer thin.

- [ ] **Extract validation rules** — move semantic checks into composable validators with focused tests.
  That keeps `Harness.validate()` small while making future checks such as duplicate IDs, orphan
  terminals, and CAN termination rules easy to add.

- [ ] **Reduce renderer coupling** — endpoint/remote-end resolution and render-time row/shield indexes are
  now shared instead of built inline in `renderers/svg.py`. SVG geometry decisions, presentation
  attributes, and DOM construction are still interleaved; continue extracting
  render planning so schematic features can be added without threading state through low-level
  drawing functions.

- [ ] **Tighten typing around endpoints and attachments** — endpoint helper protocols and an
  `AttachmentTarget` alias now exist under `loome._internal`, but many call sites still accept broad
  `object`s. Continue by adding small shared types for renderable terminal-like objects and using the
  helper types more consistently in bundle/layout APIs. Replace dynamically attached harness state
  such as wire-ID assignments and builder plans with explicit typed fields where practical.

- [ ] **Builder migrations** — add an explicit way to transfer progress across reviewed revisions.

## Larger features

- [ ] **Interactive SVG** — the sticky headers and remote-pin click-to-jump are already in place.
  Remaining interactivity work, roughly in priority order:

  1. **Expand/collapse connectors** — click a connector header (`sh-conn-` ids are already
     present) to collapse all its pin rows. Useful for large harnesses where you want to focus
     on one connector at a time.

- [ ] **Multi-page / off-page split** — for large harnesses, split into logical sections
  (e.g. per sub-system) with `OffPageReference` cross-links between sheets. The model already
  has `OffPageReference`; this is mainly a layout and CLI concern.

- [ ] **Pinout/component import helpers** — provide a workflow for creating `Component` classes from
  structured pinout data (CSV/YAML, and eventually extracted PDF tables). This would reduce the
  cost of adding new avionics boxes and make built-in component definitions easier to audit.


## Further review items

- [ ] **Power distribution** — model supply and protected sides explicitly. Keep fuse tracing out of
  upstream buses and neighboring branches. Report ambiguous feeds instead of choosing by traversal order.
- [ ] **Net queries** — expose net membership, paths and protected loads from the resolved graph.
- [ ] **Incomplete data** — distinguish unknown, intentionally omitted, invalid and inapplicable values.
- [ ] **Connector mating** — model mating halves, cavities, contacts, orientation and unused positions.
- [ ] **Component provenance** — record source document, revision, page and verification status for pinouts.
- [ ] **Build manifest** — record spec revision, Loome version, configuration and wire registry digest.
- [ ] **Progress history** — optional completion timestamps and notes, with changed-run review during migration.
- [ ] **Revision comparison** — extend physical run comparisons to device ratings and fuse schedule changes.
- [ ] **Drawing model** — plan geometry and cross-references before SVG serialization. Support alternate themes.

## Repository administration

- [ ] **Require CI checks before merge** — after the `CI` workflow has been pushed and has run once,
  configure the default branch's GitHub ruleset / branch protection to require both
  `CI / pre-commit` and `CI / test`. Keep the release workflow dependent on the same reusable
  checks so pull requests and published packages use identical gates.
