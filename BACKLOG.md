# Backlog

## Resume here

Use this file as the persistent work list. Start with the first actionable unchecked item under
Immediate priorities. Check the working tree and recent commits for partial work. Update this list
with each completed change, including remaining scope and the tests that demonstrate completion.
Keep installed N14EV constraints in [AGENTS.md](AGENTS.md) in force across every milestone.

## Phase status

This map reconstructs the review milestones from the work history. The original phase boundaries
were not recorded. Finish the correctness pass before evaluating additional features.

1. **Foundation — delivered.** Resolved wiring, fabrication plan, registry safety, installed wing
   fixtures and scoped spec loading. See `61d15db` and the completed review work below.
2. **Architecture and correctness — active.** Close the issues under Immediate priorities and run
   the suite, pre-commit, installed-wing checks and both example registry checks before pausing.
3. **Additional features — paused for review.** Reports, builder progress, stable identities and
   cut allowances have already landed. Defer new output formats, symbols, importers and UI work.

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

- [ ] Verify class wiring expansion and ambiguous ownership across registry, fabrication, drawing and terminations.
- [ ] Verify independent CAN hops through one disconnect and multi-destination shield identities.
- [ ] Route layout, colors and reports through effective connections, including instance overrides.
- [ ] Verify command output safety, failed command side effects and registry persistence.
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

- [ ] **Label printing** — add printable layouts and label-stock configuration using the cut list's printable label field.

- [x] Add harness-level cut allowances, unit conversion and rounding with separate routed dimensions.
  See `test_length_policy.py`.

## Internal cleanup

- [ ] **Resolution follow-up** — keep moving callers onto the resolved graph and fabrication plan. Expand
  multi-instance class wiring into individual physical runs where the physical pairing is unambiguous.
- [x] Support stable component identities, parallel conductors and explicit disconnect selection.
  See `test_stable_conductors.py` for registry and netlist checks.
- [ ] **Spec loader follow-up** — add a subprocess mode for isolating trusted specs with process-global side effects.

- [x] Publish test coverage in the CI job summary and log missing lines.
- [x] Use stable endpoint ordering for wire legs and keep jumpers on continuation rows within a shield priority.
  See `test_layout_ordering.py` and the inspected schematic golden.
- [ ] **Invariant testing** — extend focused invariants for
  wire-ID uniqueness, BOM/builder/netlist parity, endpoint-direction independence, declaration-order
  independence, class-vs-instance wiring, and isolation of mutable state across component/container
  instances.

- [ ] **Split oversized modules** — `bom.py`, `renderers/wires.py`, `renderers/svg.py`,
  `disconnects.py`, and `ports.py` each carry several responsibilities. Break them into smaller
  collector, model, layout, and formatting helpers so future changes have narrower blast radius.

- [ ] **Extract CLI command bodies** — move `loome` command behavior into testable functions that return
  structured results/status instead of printing and exiting directly. Keep the argparse layer thin.

- [x] Separate validation rules and surface spec, wiring and identity failures in JSON diagnostics.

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
