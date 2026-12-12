# Backlog

## Resume here

Focus on reusable software features. Use [the routing demo](examples/partial_routing.py)
for UX and tests. Van’s RV-14 sheet 55-02 illustrates shared trunks, separate left and right
paths, intermediate branches and remote disconnects. Use it as design inspiration only.
Keep aircraft-specific routing and measurements outside this implementation track.
Phases 3 and 4 are delivered. Next, try the workflow on the real N14EV harnesses.
Start with read-only registry checks, routes and a small selection of physical runs. Capture
friction before prioritizing interactive routing and full-scale bench layout.
Keep the installed N14EV constraints in [AGENTS.md](AGENTS.md) in force across every milestone.
Update this list with completed work, remaining scope and regression tests.

## Phase status

This map reconstructs the review milestones from the work history. The original phase boundaries
were not recorded.

1. **Foundation — delivered.** Resolved wiring, fabrication plan, registry safety, installed wing
   fixtures and scoped spec loading. See `61d15db` and the completed review work below.
2. **Architecture and correctness — completed.** See the review checks below and commits
   `b0f0ecb`, `7d591a6`, `305a735`, `ff7a49a` and `6931170`. Recheck with `uv run pytest`,
   `uv run pre-commit run -a` and `uv run loome validate <spec> --check-wire-ids` on each N14EV variant.
3. **Physical design — core delivered.** Routing and bundle planning, then connector faces, mating
   halves, orientation and cavity diagrams.
4. **Fabrication and verification — delivered.** Section worksheets, continuity and isolation test records,
   then label printing. Support end copies, selective reprints and blank markings. Include
   [Rhino 4200 serialization](https://download.dymo.com/UserManuals/Rhino/R4200_UG_en-US.pdf#page=13)
   batches for compatible patterns and a machine-readable queue for computer-connected printers.
5. **Design exploration and maintenance.** Interactive net tracing, reviewed builder progress
   migration, build manifests and component pinout provenance.
6. **Engineering analysis.** Electrical loads, inventory and an orderable parts BOM.
7. **Documentation and polish.** Dedicated CAN diagrams, multi-page drawings and PDF,
   explicit splice syntax, improved symbols and component importers.

The phase sequence sets priorities. The effort groupings below are reference notes.

## Phase 4 checklist

- [x] Offline [fabrication worksheet](docs/fabrication-demo.html) by bundle or selected runs,
  with pending cuts, connector views, printable results and matching-plan record import.
- [x] Continuity, manual review and distinct-net isolation candidates in CSV and JSON.
- [x] Selective label reprints, configurable stock, CSV and JSON queues and Rhino manual batches.
- [x] Regression checks in `tests/test_workshop.py`, `tests/test_cli.py` and `tests/test_as_built.py`.
- [ ] Field trial with the actual labeler and stock. Check serialization previews and dimensions.

## Phase 3 checklist

- [x] Inventory the fuselage side of all five wing disconnects for both N14EV variants.
- [x] Report coverage by physical run and disconnect side. Identify missing endpoints,
  unknown dimensions and disconnected paths. Preserve explicit zeros. Show both routed and cut lengths.
- [x] Support partially measured trunk sections and endpoint legs. Test a resolved fuselage
  side with the wing side unknown, multi-conductor cables, CAN hops and shared branches.
  See `tests/test_routing.py` and `tests/test_cli.py`.
- [x] Group next steps by affected run IDs and explain each leg and trunk measurement
  with `routes --run` and `routes --details`. Keep CSV and JSON exports stable.
- [ ] Follow up with an interactive HTML routing view. Select a missing measurement to
  highlight affected paths and inspect the routed and cut lengths for a single run.
- [x] Report trunk occupancy by section, including unmeasured paths, split sides and CAN.
  `loome trunks` supports text, CSV and JSON. Count each physical cable once per section.
- [x] Support named passthroughs on sections and optional area-based diameter estimates
  with explicit outside diameters and packing fraction. No automatic fit determination.
- [x] Add `bundle --sections` for a dimensioned schedule alongside the schematic.
  See [the demo](docs/trunk-demo.svg), `test_trunks.py` and `test_cli.py` for coverage.
- [ ] Consider a true-scale, tiled layout for bench assembly as a separate drawing mode.
- [x] Add mating halves, explicit side assignment per cavity, contact data and key-up
  face diagrams. See [the demo](docs/connector-faces.svg), `test_faces.py` and `test_cli.py`.
  Housing assignment changes affect revision and builder keys. Existing specs opt in to geometry.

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

## Follow-up architecture review

- [x] Reject duplicate disconnect slots, including inherited and numeric aliases.
- [x] Isolate singleton class wiring and shield identities across harnesses.
- [x] Exclude local shield members from cut runs, registry entries and drain coverage.
- [x] Share conductor-to-cavity assignments across revision diffs and builder progress. Require
  rechecking split cables when older progress cannot verify their pinouts.
- [x] Report CAN rail cavities per hop and use resolved disconnect colors on both N14EV variants.

Regression coverage lives in `test_architecture_regressions.py`, `test_builder_legacy_progress.py`,
`test_can_disconnect_hops.py`, `test_terminations.py` and the independent installed-wing checks.

## Review checks

- [x] Verify class wiring expansion, repeated connector slots, concrete disconnects, active colors and
  agreement across registry, BOM, netlist, drawings and terminations. See `test_graph_outputs.py`.
- [x] Identify each CAN hop and shield drain at a shared disconnect. See `test_can_disconnect_hops.py`.
- [x] Keep multi-destination shield identities stable across reversed declarations. Accept legacy progress
  only for the exact prior plan and known keys. See `test_shield_buckets.py` and `test_builder_legacy_progress.py`.
- [x] Guard CLI output collisions, including path aliases. Save IDs after successful output. See `test_cli.py`.
- [x] Separate supply and protected nets, detect multiple feeds and bypasses. See `test_protection.py`.
- [x] Locate spec errors, unsupported colors and duplicate wire fingerprints. See `test_cli.py`.
- [x] Validate unsupported wire colors, CAN membership, routes and termination placement.
  See `test_semantic_validation.py`.
- [x] Both N14EV variants validate with connector-specific acknowledgments. Routing is still incomplete.
  Run `uv run loome validate <spec> --include-acknowledged` to list remaining gaps and reasons.

## Low effort

- [x] Limit disconnect capacity with `max_pins`, including shield drains. See `test_stable_conductors.py`.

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

- [x] Retire the stale `SDSECU` placeholder task. `components/sds.py` now models the EM-6 and documents its source.

- [ ] **`BusBar` schematic symbol** — `BusBar` currently renders as a small filled rectangle
  (`primitives.py`). Should instead draw a labeled horizontal bar with tap-point markers,
  matching its role as a shared power rail.

- [x] Preserve primary-conductor notes and add `notes(..., pin=...)` and `notes_all()`. See `test_ports.py`.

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

- [x] Show unanchored terminal and splice runs in whole-harness drawings, including disconnect sides.
  See `test_terminal_wiring_render.py`.

- [ ] **Export compatibility** — document JSON schemas, versioning and migration policy for downstream tools.

- [ ] **Part metadata and richer BOM rows** — let components, connectors, terminals, pins, and
  disconnects carry optional manufacturer part numbers, connector housing references, contact
  part numbers, backshells, seals, and quantities. The BOM can then move from wire inventory
  toward an orderable build list.

- [x] **Label printing** — add printable layouts and label-stock configuration using the cut list's printable label field.

- [x] Add harness-level cut allowances, unit conversion and rounding with separate routed dimensions.
  See `test_length_policy.py`.

## Internal cleanup

- [x] Expand per-instance class wiring for unambiguous runs. Reject ambiguous class pairs and shared
  shield templates that need per-instance declarations before producing physical runs.
- [x] Support stable component identities, parallel conductors and explicit disconnect selection.
  See `test_stable_conductors.py` for registry and netlist checks.
- [ ] **Spec loader follow-up** — add a subprocess mode for isolating trusted specs with process-global side effects.

- [x] Publish test coverage in the CI job summary and log missing lines.
- [x] Use stable endpoint ordering for wire legs and keep jumpers on continuation rows within a shield priority.
  See `test_layout_ordering.py` and the inspected schematic golden.
- [x] Add invariant tests for identity, direction, declaration order, class overrides, per-instance
  state and report parity. See the review checks above and `test_can_bus_line.py`.
- [x] Separate protection tracing, port binding, CAN disconnect planning, shield planning, remote boxes
  and CAN row selection into dedicated modules. Keep layout and reports on resolved wiring.
- [x] Keep argument parsing in `cli.py` and return command status and diagnostics from `_internal/commands.py`.
- [x] Separate validation rules and surface spec, wiring and identity failures in JSON diagnostics.
- [x] Type harness assignments and bundle endpoint lookups. Share attachment resolution across
  CAN, bundle schedules and harness lengths. Keep the builder tied to the assigned fabrication plan.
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

- [x] Separate power distribution from schedule formatting. See `protection.py` and `test_protection.py`.
- [x] Query net membership and paths, with optional excluded wires and traversal boundaries. See `test_net_queries.py`.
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
