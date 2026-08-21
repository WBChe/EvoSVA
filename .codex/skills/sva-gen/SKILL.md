---
name: sva-gen
description: Generate correct, requirement-mapped SystemVerilog Assertions from RTL and specifications using structured requirement decomposition, assertion patterns, assumptions, covers, and bind-based SVA techniques.
---

# Structured SVA Generation

## Mission And Boundaries

Generate requirement-mapped SystemVerilog Assertions from RTL and specification evidence.

Priorities:

1. Preserve correctness: no false, over-strong, or over-constraining properties.
2. Improve requirement coverage with assertions that match RTL semantics.
3. Add covers that demonstrate legal operation and important assertion antecedents.
4. Keep generated SVA bind-based when practical; do not modify RTL behavior or interfaces.

Do not invent unsupported protocol guarantees, latency bounds, reset values, or environment constraints.

## Required SVA Style

- Use stable names:
  - property: `p_<obligation>`
  - assertion: `a_<obligation>`
  - assumption: `as_<constraint>`
  - cover: `c_<scenario>`
- Use one explicit clocking event per property.
- Use one primary obligation per assertion.
- Use `disable iff` for normal operational properties, but not for the reset behavior being checked.
- Guard `$past` when the previous active cycle may not exist; `disable iff` is not enough across reset release. Add an explicit previous-cycle reset-valid predicate before comparing against `$past(...)`.
- Use declared, in-scope signals only.
- Prefer parameters or derived expressions over duplicated magic widths.
- Keep assumptions, assertions, and covers separate and named.

## Required Design Facts

Before generating SVA, extract and record:

- clock edge, reset polarity, reset synchrony, and reset values
- input/output interfaces, handshake events, stalls, transaction boundaries, and terminal events
- visible internal state: FSMs, counters, buffers, status flags, done/ready bits
- for registered condition/status flags, record the reset, clear, set, enable, and default-hold priority before choosing same-cycle versus next-cycle timing
- for configurable counters, record the exact next-count equation, clock-enable gating, clear/set/decrement priority, zero-boundary wrap or underflow behavior, encoded-output relation, and level/status flag set, clear, shared-hold, and no-update branches before writing either complete-counter or sparse reachability checks
- for configurable counters with separately computed next-value branches, record each branch equation and the final selected-next mux relation before adding status-level priority or hold refinements
- after computed-next branch and selected-next mux checks prove, classify follow-on bridge candidates by whether they reach a distinct RTL structure: mux-to-register capture, zero-boundary selected capture, and selected branch-to-encoded-output capture are neutral if they all prove with full reachability and unchanged structural metrics
- after configurable-counter branch logic plateaus, identify the internal register or owner signal that truly drives each exposed output and record the owner-to-output handoff relation before adding another boundary decrement or branch-equality variant; for encoded registered outputs, distinguish the current-cycle combinational next equation from the prior selected value captured by the output register
- for counters or status groups with clear-dominated registered outputs, record whether clear forces the next branch outputs and the captured registers to zero before adding coincident status-priority or rewind-clear maintenance checks
- for completed or terminal outputs, identify the register owner, every legal post-completion recapture/update branch, and the exact condition that makes the output hold
- for phase-selected datapaths, record the exact phase predicate, boundary subcase, selected-owner load, non-selected-owner hold, and next-cycle observable outcome before writing branch covers
- for long-latency traceback, decoder, or staged recovery datapaths, record shallow local stage captures, phase enables, complementary holds, phase-selected address/write owner loads, selection-to-memory data captures, narrow owner input loads, display/output phase-delay selectors, selected address-load pairs, adjacent output-select relations, top-level producer/output capture paths, encoder or producer branch equations, producer-to-consumer handoff timing, traceback-unit output/write-enable register handoffs, selection-specific local output behavior, exact local control reset/disable/falling-selection branches, selector-buffer captures, and small next-state slices before attempting terminal, end-to-end latency, broad assumptions, or wide ACS/path-cost properties
- before binding directly to memory arrays or memory-owner modules, record the exact synchronous read/write semantics: read latency, write-first versus read-first behavior, same-address write/read priority, output register timing, address capture timing, and enable/hold behavior. If any of these are inferred rather than explicit, treat memory-owner assertions as bounded risk candidates rather than the main proof/formal path
- after traceback/local branch refinements prove cleanly but proof/formal coverage plateaus or regresses, classify extra selected-output slices and additional next-state slices as same-family maintenance unless they reach a distinct owner, branch, or visible handoff not already covered
- for recurrence-based datapaths, record the RTL-derived next-value formula, update enable, no-update hold case, output capture relation, and downstream valid/data boundary before choosing boundary or latency-only checks
- after a recurrence/source contract proves but the consumer transform remains weak, record short stage-register pipelines, coefficient/data delay chains, and their local update cadence before adding wider boundary or formatting assertions
- for streaming window or address controllers, record the nonwrap advance, every wrap/rotation branch, write-address enable and hold cases, and the downstream pipeline registers that capture the selected data
- for pre-terminal or pre-wrap boundary cases, record the exact current-cycle boundary predicate and the next-cycle advance into the terminal/wrap state before adding either an assertion or a cover
- for comparator, sorter, median, or selection networks, record the exact RTL input lane mapping, intermediate registered stage ownership, and final selected-output formula before asserting network outputs or output stability
- for replicated comparator, sorter, median, pixel, or selection network instances, record every replicated instance's port mapping, the adjacent final compare/select nodes inside each owner, and any pre-wrap or pre-terminal pipeline alignment branch before deciding whether a common network formula, output pipeline capture, or full replicated-owner wiring is the next structural refinement
- for output pipeline owners, record both sides of the final handoff: upstream computed result signals, the pipe owner's load input pins, and the registered output capture relation before choosing between input-wiring and output-capture refinements
- datapath relations: capture, shift, reorder, transform, accumulator, and output mapping
- hierarchy and bind scope: top-level ports, safe internal observation points, and checker aliases
- for bus-front-end wrappers around FIFOs, serial engines, memories, or other deep owners, record whether downstream status/data inputs are driven by proof-risky logic such as combinational self-dependencies, black boxes, or long protocol state machines; when risk exists, start with a checker bound to the front-end submodule and assert only local decode, ready, register capture, write-strobe behavior, and data/status passthroughs whose source is already stable and directly wired before tying deeper status/data back to downstream owners
- before asserting internal FIFO boundary behavior, record the exact write/read enable source, empty/full flag equation, simultaneous read/write priority, blocked-operation hold rule, pointer width, counter saturation or wrap rule, and whether the observed FIFO instance is actually reachable from the bus/front-end transaction being covered. For bus-front-end FIFOs, also record the APB-like visible accept/strobe that drives the FIFO owner and the owner-local counter/pointer advance or blocked-update branch that should follow.
- before asserting serial-engine or I2C-like local state transitions, record the full branch priority, mode/config gating, timeout/count comparisons, sampled line values, status flag ownership, output line mux priority, and next-state combinational defaults; shallow mode/status/output-mux equations can be a safe first child-module connector when they are exact RTL equations and all covers remain feasible, but treat idle-to-start or response-phase covers as suspect until a parent-visible command and a local next-state outcome are both reachable
- explicit environment constraints from RTL comments/spec only

Use this compact fact shape in generation reasoning:

```text
Design facts:
- clock/reset:
- transaction boundary:
- state/counter:
- datapath relation:
- observable completion:
- assumptions allowed:
```

## Requirement Decomposition

Split requirements into atomic obligations before writing properties.

| Obligation class | Use when | Preferred pattern | Avoid |
| --- | --- | --- | --- |
| `reset_known_value` | RTL/spec defines reset values | reset property without disabling reset check | treating reset proof as operational non-vacuity |
| `control_equation` | status, ready, ack, or flag is a combinational relation | invariant or same-cycle implication | shallow aliases with no requirement value |
| `causal_next_state` | registered state changes on a condition | `antecedent |=> next_state` | broad antecedents that mix unrelated branches |
| `counter_transition` | counter shifts, increments, clears, or reaches terminal state | branch-specific next-state property | one property covering every branch at once |
| `handshake_protocol` | transfer/acceptance semantics are stated | acceptance and post-acceptance transition | invented ack/latency behavior |
| `data_integrity` | capture, reorder, transform, or output relation is defined | formula-derived equality or capture-to-output property | hand-picked bit or byte slices |
| `constant_structure` | RTL defines sparse constants, masks, or fixed zero/one fields | narrow invariant over formula-backed constant fields | broad datapath equality or guessed constant positions |
| `terminal_completion` | done/ready/output-valid marks completion | terminal assertion or requirement-visible cover | arbitrary late-status conjunctions |
| `signal_stability` | state/output must hold under done/stall/no-update | stability property with transaction context | stability without the condition that requires it |
| `environment_assumption` | spec explicitly constrains inputs | narrow input-only assumption | assuming DUT outputs or internals |
| `cover_reachability` | a legal scenario should be shown reachable | operational or terminal cover | covers contradicting requirements |
| `boundary_condition` | a mode bit, low counter bit, empty/full flag, or zero case changes control, state, or datapath selection | boundary control/data implication plus the resulting update, hold, or terminal effect | broad boundary covers without a behavioral consequence |

## Pattern Cards

### Reset State

Use when RTL defines reset behavior. Do not disable the reset being checked.

```systemverilog
property p_reset_clears_state;
  @(posedge clk)
    reset |=> state == '0;
endproperty
a_reset_clears_state: assert property (p_reset_clears_state);
```

Purpose: verify reset correctness and establish known starting state.

Failure modes:

- wrong reset polarity or timing creates a real property failure
- reset-generated witness/precondition covers may be unreachable; do not count them as operational non-vacuity
- many reset-only assertions can inflate unreachable generated covers; prefer one compact reset-state property per checker scope unless separate reset obligations are requirement-visible
- when reset assertions prove but generated reset covers are unreachable, keep the reset check as correctness evidence and move non-vacuity to post-reset operational events rather than adding more reset- or boundary-conditioned covers
- if a reset-only assertion is not a distinct requirement and its generated covers are the only unreachable items, remove that optional reset check before expanding the cover set; preserve reset confidence through existing reset obligations and feasible post-reset behavior

### Control Equation

Use for same-cycle RTL equations such as `ack == ready && !busy`.

```systemverilog
property p_ack_matches_accept;
  @(posedge clk) disable iff (reset)
    ack == (ready && !busy);
endproperty
a_ack_matches_accept: assert property (p_ack_matches_accept);
```

Purpose: verify control/status consistency.

Guardrail: local control aliases are not enough by themselves; connect important controls to next-state, data handoff, or visible completion when that behavior is specified.

Registered-flag guardrail: do not assert helper-controller condition flags as same-cycle equations unless RTL assigns them combinationally. For flags registered under reset, enable, clear, or set priority, assert the nonoverlapped next-state effect and include the higher-priority branches explicitly.

### Causal Next-State

Use for registered update behavior.

```systemverilog
property p_accept_sets_busy;
  @(posedge clk) disable iff (reset)
    accept |=> busy;
endproperty
a_accept_sets_busy: assert property (p_accept_sets_busy);
```

Purpose: verify registered cause/effect behavior.

Guardrail: split branches. Prefer multiple branch-specific properties over one broad property that is hard to prove or semantically ambiguous.

Proof/coverage rule: when a controller alternates phases or updates different state elements on different completion pulses, assert each phase's next-state effect and the complementary hold behavior separately. This tends to make proof cores use the state/control path more effectively than boundary-only checks.

Refinement rule: if a state vector has distinct clear, shift/update, and hold cases, write separate branch properties for those cases rather than an unconditional global next-state equation. Unconditional equations can prove while leaving useful control and coverage structure under-observed.

Complete-relation guardrail: a complete next-state relation is useful as a correctness scaffold, but do not keep expanding it once it proves and reports still show proof or formal gaps. Move the next refinement to branch-exact obligations that connect the state update to a visible result, terminal condition, or owner-local load/hold effect.

Phase-gated datapath rule: for controllers that select between multiple datapath owners on a progress pulse, assert the mode toggle, source shift, selected owner load, non-selected owner hold, and final result capture as separate nonoverlapped obligations. This bundle is stronger evidence than isolated mode/control aliases, but it still needs feasible operational covers and visible completion/output relations when proof or formal coverage remains low.

Recurrence-source rule: for LFSR, PRNG, CRC, scrambler, or other recurrence-driven sources, first assert the combinational next-value recurrence, then the enabled register update, the disabled hold case, and the registered output capture from the computed next value. After that source-local contract is proven, connect it to the next pipeline or formatter with valid/data boundary equations. This bundle tends to exercise proof and formal structure more directly than starting with only downstream latency, sign/format, or boundary covers.

Stage-pipeline refinement rule: once the source-local recurrence or producer contract is clean, improve a weak transform/consumer block with narrow register-chain obligations over immediately adjacent stages: data-delay chains, coefficient-delay chains, valid-shift chains, and source-to-stage captures. Prefer one or two short local chains per candidate over broad boundary tables or long-latency end-to-end formulas; if reset-only output checks reduce cover reachability without improving proof/formal coverage, treat them as low-priority maintenance checks.

Address/window pipeline rule: for streaming filters, line buffers, sliding windows, or similar address-driven pipelines, pair branch-complete address/counter updates with the immediate registered data captures they feed. Include nonwrap advance, wrap rotation/default, valid-enabled write advance, invalid write hold, and adjacent pipeline-register capture obligations when those branches are RTL-defined; thinner address-only variants may prove but leave proof/formal structure under-observed.

Arithmetic-stage rule: for pipelined fixed-point or polynomial transforms, after delay chains prove, add one local arithmetic stage at a time: registered add/accumulate from already-delayed operands, truncation or rounding from the immediately previous register, or sign restoration from the delayed sign bit. Prefer the arithmetic stage that owns a new register or rounding decision before adding final output-format checks; final formatting can be correct but may contribute less proof coverage than the preceding accumulate/round stage.

Final-format rule: once source recurrence, delay chains, and accumulate/round stages are proven, a compact final output-format property can strongly connect transform internals to the visible output. Express the final mux/sign/format relation from the immediately previous registered operands in one local property, and include the sign or mode shift that feeds it. Do not add this before the arithmetic stage it depends on has been checked.

Selector-chain rule: when a transform still has proof/formal gaps after arithmetic and output-format checks, assert the local selector chain that chooses coefficients, masks, or segment behavior: detector result capture, small control-bit capture, and the derived address or selector equation. These selector-chain checks can be more useful than additional coefficient-delay or arithmetic-slice aliases when they connect the datapath to the branch/control choice.

Masking-stage guardrail: after selector capture is proven, prefer the masked-data capture relation before enumerating many mask constant cases. A single `masked_value <= source & mask` style obligation can be a better proof connector than explicit boundary/default mask branches; reserve mask-case enumeration for a small, report-supported target because it can be proof-expensive or timeout-prone.

Valid/reset connector rule: after datapath, selector, arithmetic, and output-format checks are in place, a compact valid-shift or registered reset-output property can substantially improve proof usage by tying control qualification to the completed datapath. Use this as a late-stage proof connector, and watch cover reachability because reset-output checks can add generated unreachable covers.

Helper-bind risk rule: binding directly into combinational helper ROM/tree modules can be useful only as a bounded exploration candidate. Prefer parent-visible delay, selector, and coefficient-register relations first; helper-local output tree or ROM capture checks may be proof-expensive and should not be the only promotable path in a round.

Operator-input wiring rule: after pipeline registers and final formatting are covered, assert the immediate input wiring into arithmetic operators before attempting helper internals. Tying multiplier/MAC inputs to the already-proven delayed operands, coefficients, and control-derived values can raise COI and proof coverage with lower risk than proving the operator or helper implementation itself.

Chained-operator rule: after the first arithmetic operator input wiring proves and raises structural coverage, connect the next operator's inputs to the preceding computed stage before adding more endpoint latency checks. Chaining operator-input ownership through the pipeline can close COI/proof gaps more effectively than adding more slice aliases or top-level latency assertions, while formal coverage may remain limited by unasserted helper internals or large tables.

Phase-cover refinement rule: when a phase-selected datapath already has clean load/hold assertions, make covers mirror the exact next-cycle branch outcome under the same effective predicate, including any relevant boundary subcase. Avoid abstract multi-cycle selected-phase sequence covers unless each step is an RTL-valid progression and prior evidence shows the full sequence is reachable.

Selected branch rule: when a phase or mode selects between two producer registers, write paired properties for the selected producer load and the non-selected producer hold under the same effective branch predicate. Do not replace this with a broad output-hold rule based only on one phase being inactive; another selected or completion branch may still legally recapture the output.

Boundary-bit datapath guardrail: do not infer accumulator or result preservation from a scalar/control boundary bit alone. First rederive the effective selected branch from RTL priority, phase, pulse, enable, and computed-next-value logic; if the boundary suppresses one operation but another branch can still update the register, assert the actual selected load/hold effect instead of a broad preservation property.

Initial exploration rule: when starting from a sparse baseline, complete top-level next-state and output/status mapping contracts can be a better first increment than deep local phase checks. Move into deep controllers after the top-level contract is clean or reports identify a specific weak owner.

Long-latency decoder rule: when a decoder, traceback, or staged recovery block has terminal/end-to-end antecedents that are not yet reachable, start with shallow module-local relations: adjacent pipeline captures, phase-enable set/hold effects, phase-selected address/write owner loads, selection-to-memory data capture, selected-buffer load, complementary hold, narrow owner-input load, and one-step output-select capture. Reintroduce terminal, sticky-done, end-to-end latency, or wide ACS/path-cost obligations only after covers or reports show the relevant local phase and branch are reachable.

Adjacent owner-load rule: in phase-selected memory-bank, traceback, or decoder pipelines, prioritize branch-exact next-cycle assertions that the selected owner loads the RTL-derived address/write controls while non-selected owners hold. Selection-to-memory data captures can be strong COI connectors when they bind a selector directly to adjacent memory-bank data inputs, but they may leave proof and formal coverage mostly unchanged; use them to open the structural cone, then move to narrower owner-load, result handoff, and visible output-select checks for proof/formal progress.

Display/output phase connector rule: after memory-bank selection and TBU/display phase enable checks are clean and COI is already high, a compact assertion-only bundle over display/output phase-delay selectors, selected address-load pairs, and the immediately adjacent output mux can be a low-risk proof/formal connector. Prefer it before widening into ACS or path-cost logic when the reports show output-phase handoff remains weak; keep TBU phase owner-input loads as clean secondary checks unless they show stronger candidate-unique movement. When a display/output connector is already present but proof/formal coverage remains low, bind the next refinement at the traceback or output-register owner and assert the adjacent output/write-enable register handoff plus selection-specific local behavior, such as selected-phase load/write and non-selected clear/hold. After that owner handoff is clean, prefer exact TBU-local control branches, including disable-driven state reset, falling-selection reset, selector-buffer capture, and small selected/unselected next-state slices, before another decoder-to-TBU handoff. If those local branch refinements prove but reports show no durable proof/formal gain, do not keep enumerating selected-output register slices or more next-state slices as an optimization path; keep the smallest exact slice only as clean maintenance evidence, then move to a distinct top-level or producer-owner path that is outside the saturated TBU/display cone, such as a producer output capture, error/status counter handoff, or branch-local output equation. In late final-polish rounds for this class, prefer the smallest producer-to-consumer handoff that crosses the visible boundary, or a distinct encoder/producer branch equation that reaches a different RTL branch, when candidate-unique reports show even slight directional proof/formal movement. Treat compact restatements of already covered top-level staging as neutral or lower-value maintenance unless they expose a new owner, branch, or timing boundary. Treat display input handoff aliases as clean secondary connectivity checks: keep them when they prove and preserve reachability, but do not use them as the main optimization path when candidate-unique reports show lower proof/formal movement than a distinct top/producer owner path. Once producer branch coverage exists, simple producer-consumer port aliases and top-output aliases are clean maintenance checks rather than optimization targets unless they expose a new timing boundary; carry any remaining proof/formal gap explicitly instead of expanding aliases. These local branches can be higher-value proof/formal refinements than clean upstream handoff checks, which remain useful as secondary connectivity evidence.

Memory-owner timing guardrail: direct assertions over memory internals, same-address write/read behavior, or memory output contents are high risk unless the RTL's synchronous timing is exact and local. Decompose them into bounded read-latency, write-enable/address capture, output-register load, and hold obligations before asserting returned data; if a memory-owner assertion produces a counterexample while adjacent handoff paths prove, move the main refinement back to top-level producer capture, selected owner-load, or display/input handoff checks rather than broadening memory data properties.

Wide branch-capture guardrail: for ACS, path-cost, branch-metric, or replicated decoder networks, do not combine validity, selection vectors, normalization, and all path-cost lanes in one candidate unless prior reports show that exact branch is cheap and reachable. Split the refinement into one narrow ACS input, one selection/control register, one normalization branch, or one state/lane owner capture at a time; broad all-branch captures are timeout-prone and should be paired with safer local owner-load alternatives.

Branch-priority rule: for byte, bit, or serial controllers with default assignments followed by prioritized branches, assert each branch using the RTL's effective next value after defaults and overrides. Do not assert a pulse or state transition from a branch condition alone when a higher-priority reset, arbitration/error, stop, or enable branch can override it.

Continuity rule: when a byte/transaction controller mediates between a top-level interface and a lower-level bit/serial engine, prefer conservative branch refinements that tie exact command timing, priority, shift/load/count updates, and completion/ack behavior back to top-level continuity. These branch-specific obligations can close proof and formal gaps more reliably than adding reset-heavy checks or cover-heavy refinements in a deeper helper controller.

Bridge-front-end isolation rule: when a bus bridge instantiates downstream FIFOs or protocol engines with unstable or expensive cones, bind the first promotable candidate at the bus/front-end decoder and keep assertions local to address acceptance, strobe generation, ready decode, configuration-register capture/hold, and directly wired data/status mirrors. This is a positive starter pattern because it can prove cleanly and preserve cover reachability while still tying APB-like decode to visible register and strobe behavior. Treat status/data passthroughs from FIFO or serial-engine outputs as a later bounded-risk refinement; adding them too early can pull in downstream combinational loops or long protocol state and prevent report generation.

APB-local plateau guardrail: if several front-end-only bridge candidates all prove with identical COI, proof, formal coverage, and cover reachability, classify setup-phase idle checks, register-address no-strobe checks, unsupported-direction ready checks, and similar local decode variants as maintenance. Keep the smallest correct APB-local increment as a fallback, but seek a distinct safe cone or explicitly carry the residual downstream/FIFO gap instead of attributing metric improvement to equivalent decode variants.

No-reset bridge rule: for controllers that have no external reset and rely on `initial` startup values, configure Jasper with a free-running reset environment such as `reset -none`; do not invent a constant reset expression or pseudo-reset signal. Treat startup-state assertions as branch-local transition checks only when their antecedent names the explicit RTL startup state, and do not assume the design starts there unless the formal harness honors initial state. In the first promotable round, prefer exact idle/decode, request-capture, and shallow child-engine transfer checks with feasible covers over status-polling or completion loops.

Startup override connector rule: when a no-reset bus/serial controller temporarily muxes top-level serial pins away from the child engine during startup, a compact assertion-only bundle over the override select and directly assigned output pins can be a low-risk structural connector. Prefer exact same-cycle output mux relations before adding more read-data or idle-state variants when reports show proof/formal coverage remains below target and all candidates are otherwise clean.

Read-data capture connector rule: after front-end decode, child-engine transfer, and startup override checks are clean, a narrow read-data capture assertion that ties the valid child-engine return word to the bus-visible endian or lane mapping can improve proof/formal coverage with low risk. Keep the antecedent on the exact RTL data-valid branch and use `$past` for source data sampled by nonblocking assignments; treat local idle-status read variants as clean maintenance if they trail the bus-visible data capture in proof/formal metrics.

Read-ID/control-return connector rule: once ordinary data-read capture is clean, small bus-visible control-return checks such as read-ID or configuration readback can be useful next connectors. Guard the property with the RTL's exact valid/result phase indicator and any phase discriminator reused by the state machine, then relate the returned bus word and acknowledgement to the prior child-engine result/request owner. Prefer the return path with stronger candidate-unique proof/formal movement over local status-read maintenance.

Read-idle maintenance rule: after the main bus-visible read and read-ID paths are already connected, a read-idle local status read can become the best low-risk maintenance increment when it preserves all-proven status and gives slight COI/proof/formal movement. Keep it narrow to the local no-device-access control address and retain the split-strobe mutual exclusion guard; do not combine it with additional readback maintenance solely to increase assertion count.

Split-strobe decode guardrail: for bus front ends with separate data and control strobes, include the RTL's mutual-exclusion predicate in every control-register assertion. A control read/write property that omits `!data_strobe` can be false when the RTL gives the data path priority. Likewise, busy/write-in-progress properties must include the write-protect, write-enable, and data/control priority branches that can legally acknowledge or hold instead of entering the polling state.

Wait-to-idle cleanup guardrail: in SPI/QSPI bus controllers, do not assert that a wait/cleanup state always clears request, hold, or strobe controls on the immediately following cycle unless the antecedent excludes the RTL's legal final-transfer or branch-entry residue. A return-to-idle property guarded by the concrete idle condition can prove while a broad cleanup assertion over the whole wait state produces a counterexample. Prefer the guarded return relation first; add unconditional cleanup only after checking default assignment order, nonblocking update timing, and any preceding SPI busy/write branch.

Guarded read-idle return rule: a wait-to-read-idle return can be a useful proof/formal connector when it is guarded by the exact child-engine idle condition, chip-select idle level, and no-new-write predicate. Pair the return-to-read-idle state relation with only the control cleanup that is assigned on that same guarded branch. Do not generalize this success to status-read valid branches unless the local-status versus external-status return mux and address subcase are separately derived.

Front-end idle refinement guardrail: unselected, setup-only, enable-without-select, and register-read/no-strobe checks are good low-cost correctness anchors for APB-like front ends, but they usually remain in the same local decode cone. Once they prove with unchanged structural metrics, do not keep enumerating idle subcases as a coverage strategy; use them only to preserve a fast fallback while investigating a separate safe owner.

FIFO owner-boundary rule: internal FIFO empty/full, pointer, and counter boundary assertions become a strong bridge refinement only when the FIFO owner-local update or blocked-update branch is driven by an already-proven parent-visible accept/strobe. Prefer one FIFO direction and one boundary branch at a time: flag equation, accepted-strobe advances owner counter/pointer, or full/empty blocks the corresponding owner update. Keep the assertion tied to the bus-visible event and the immediate owner register effect; standalone FIFO boundary checks without that parent path are neutral maintenance.

FIFO cover guardrail: high checker COI from FIFO flag, pointer, or counter assertions is not enough if generated or manual FIFO owner-boundary covers are unreachable. When a FIFO boundary candidate proves but loses cover reachability, keep only the bus-visible accept/strobe and the one owner-local update whose antecedent is covered; demote the unreachable direction or full/empty boundary to diagnostic evidence until the parent transaction path is proven reachable. If assertion-only FIFO owner-boundary checks prove and materially connect counters, pointers, and flags to the parent strobe without adding manual unreachable covers, they can be a strong proof/formal connector even while cover cleanup remains separate.

Serial-engine shallow-cover guardrail: do not optimize a serial or I2C-like engine by adding shallow local state covers, reset/default checks, or idle-to-start next-state assertions before the command mode, line-sampling condition, timeout/counter branch, and parent-visible request are aligned. A local state transition can be all-proven and still carry non-vacuity risk if its generated witness or precondition is unreachable, or it can be a correctness failure if the branch predicate omits RTL priority or uses an infeasible line/config conjunction. Decompose local entry checks into branch-priority equations, command acceptance, count/timeout gating, and one reachable next-state outcome before adding more covers.

Serial-engine local connector rule: when APB/front-end and FIFO candidates either plateau or create reachability risk, a shallow checker bound at the serial-engine owner can be a useful next step if it stays on exact mode decode, status mirroring, output-line mux, and enable/drive priority equations. Keep these as assertion-first control/boundary checks with a small feasible cover set, and postpone deeper start/ack/timeout state sequencing until the command path and sampled-line predicates are established.

Serial-phase stacking guardrail: after serial mode/status/output-mux connectors and FIFO owner assertions already give strong structural coverage, do not assume adjacent serial phase transitions or extra APB-local decode checks will improve proof/formal coverage. Treat them as bounded experiments; if they add generated unreachable covers or move proof/formal backward, remove the optional phase/decode increment and return to the smallest owner contract that preserved the stronger metrics.

Round-to-round recovery guardrail: if a later major promotes a lower-value combination because all same-family alternatives are also weak, do not keep replaying prior APB/FIFO/serial-phase mixtures. Move the next exploration to a distinct owner or lifecycle branch, such as reset-to-idle owner state, direct top-level handoff wiring, or completion/status retention, and keep the lower-value mixture only as the current correctness base.

Reset-owner cover guardrail: reset-to-idle owner assertions can expose useful state and prove cleanly, but they often add unreachable generated reset/precondition covers. Use them as diagnostic or assertion-only maintenance unless reports show reset covers are feasible; prefer operational completion or handoff branches when promotion depends on cover reachability.

Timeout-owner refinement rule: for serial engines with an explicit timeout or idle watchdog counter, a branch-exact assertion over the idle state, sampled line conditions, timeout bound, increment case, and clear case can be a strong operational proof/formal connector. Prefer this after basic mode/status and FIFO owner contracts are clean, and keep covers limited to the concrete count branch.

Timeout-handoff pairing rule: after a timeout/idle owner branch proves, a small set of direct top-level handoff equations can improve structural continuity without changing protocol depth. Prefer status/data/reset handoff aliases over response-sampling refinements when reports show response sampling lowers proof/formal movement.

RX-entry guardrail: receive-side start/entry state assertions are high risk unless the full RTL priority is captured, including mode gating, sampled line values, timing counter equality, and default branches. A failed RX entry assertion should be decomposed before adding adjacent RX phase covers; narrow RX data-sampling checks that prove but reduce proof/formal coverage should be treated as maintenance rather than an optimization path.

Baseline recovery rule: when an exploratory RX, response-sampling, or reset-owner increment proves weaker than the previous timeout-handoff baseline, regenerate a recovery candidate from the stronger baseline before continuing. Treat the weaker proven checks as optional maintenance unless they later combine with a distinct owner to improve reports.

Late response-sampling rule: sampled-line response assertions can be acceptable as final maintenance when they prove cleanly and preserve operational cover reachability, but they should not replace timeout, FIFO owner, or top-handoff contracts as the primary proof/formal drivers. Keep them narrow and compare against RX sampling and reset diagnostics before promotion.

Post-threshold maintenance rule: once proof, formal coverage, COI, and cover reachability are already clean, prefer assertion-only top-level state-maintenance obligations that preserve existing behavior without expanding the cover set. Good candidates include disabled-write register hold, sticky status/interrupt retention when no set or clear event fires, and narrow command/control low-bit clear behavior when the RTL explicitly self-clears or masks those bits.

### Counter Transition

Use for shift, increment, clear, or terminal counter behavior.

```systemverilog
property p_counter_clears_on_ack;
  @(posedge clk) disable iff (reset)
    ack |=> count == '0;
endproperty
a_counter_clears_on_ack: assert property (p_counter_clears_on_ack);
```

Purpose: verify progress and control sequencing.

Guardrail: a local counter property is strongest when tied to transaction completion or observable behavior.

Correctness guardrail: before using counter assertions as structural coverage targets, match the exact RTL enable, default assignment, clear/set priority, branch override order, wrap/underflow rule, and registered timing. A counterexample on a counter increment/decrement property is a semantics bug to decompose first, not evidence that the counter cone should be optimized with broader or more optimistic structural assertions.

Isolation guardrail: when counter-step timing depends on default assignments, enable gating, or branch overrides that have produced a counterexample, isolate that counter family in its own repair candidate or defer it. Do not mix the suspect counter-step obligation with unrelated datapath, memory-bank, or display/TBU increments, because the failing timing semantics can mask otherwise valid structural improvements.

Configurable-counter rule: for parameterized counters with computed next-state logic, assert the RTL-derived next-count equation, each distinct computed branch equation, clear/decrement priority, zero-boundary wrap or underflow result, selected-next mux relation, and encoded output update as separate branch-exact obligations. Pair level/status flag assertions with the exact next-count set predicate, the rewind/clear predicate that clears them, and a shared no-update hold branch when both flags are retained by the same RTL condition; this is stronger proof and coverage structure than a broad complete checker or sparse reachability-only cover set.

Clock-enable hold rule: when a counter or status group is gated by a clock-enable, add one precise disabled-enable hold assertion over the registers actually blocked by that enable. This can preserve proof/COI/formal structure after removing optional reset-only checks, while fragmented boundary-only variants may improve reachability but leave structural metrics lower.

Counter plateau guardrail: when exact next-count, clear/enable priority, encoded-output capture, boundary wrap or underflow, and level/status set/clear/hold assertions all prove with full cover reachability but structural metrics stay flat, treat binary-vs-encoded output capture refinements, status-retention variants, level/status hold refinements, set-preserves-decrement paths, enabled clear-from-zero cases, and forward/rewind next-branch equality checks as neutral maintenance evidence. Do not attribute final-polish improvement to one of those equivalent counter refinements unless candidate-unique reports show directional metric movement; keep only the smallest correct assertion-only increment, carry the residual proof/formal gap forward, or move the next attempt to a distinct structural proof target such as parent-visible completion, result capture, owner-local handoff, or an unobserved branch outside the already-saturated counter/status cone.

Computed-branch refinement rule: after output/status checks plateau in a counter or mode-selected state machine, target internal computed-next branches and the final mux that selects among them before adding more level-priority or hold-maintenance variants. Distinct branch equations plus the selected-next relation can exercise proof/formal structure that status-only set, clear, and retention properties leave under-observed.

Bridge plateau guardrail: after computed-next branch equations and the selected-next mux relation are already proven, do not keep repeating the same bridge family across mux-to-register capture, zero-boundary selected capture, and selected branch-to-encoded-output capture when each variant proves cleanly, all covers are reachable, and COI/proof/formal metrics are identical. Keep the smallest exact bridge assertion as maintenance evidence, carry the residual proof/formal gap forward, or seek a truly distinct RTL structure outside the saturated counter branch and encoded-output cone.

Visible-logic plateau rule: if all visible counter branch, clear, enable, selected-next, encoded-output, and level/status maintenance families prove cleanly with full reachability and identical metrics, classify the remaining proof/formal gap as not addressed by the currently visible counter logic. Do not spend the next attempt on another equivalent branch-preservation, level-hold, or next-branch-equality variant unless a new RTL-visible owner, handoff, or observable result relation is identified.

Internal-owner output handoff rule: when computed-next, selected mux, clear priority, decrement-to-zero boundary, and forward/rewind branch-equality checks have already plateaued, assert the exposed output's exact relation to the internal owner register or selected owner signal. For encoded registered outputs, use the RTL's capture timing: on an enabled update, relate the output to the prior selected next value or registered owner with `$past`, and use same-cycle equality only for truly combinational encoders. Do not assert the current output equal to a current-cycle next expression built from the current owner value. Prefer one narrow owner-to-output invariant or enabled capture relation over another boundary decrement-to-zero or branch-equality maintenance check; treat the gain as slight unless candidate-unique reports show larger proof/formal movement.

Clear-priority registered-output rule: when clear has priority over set, decrement, rewind, or status-maintenance branches, prefer a reachable clear-priority relation that drives both computed branch outputs and the next registered state/output to zero. Do not replace that with coincident status-priority or rewind-clear maintenance properties when those variants only prove the same proof/formal structure and reintroduce unreachable generated covers; keep them only as correctness guardrails if their antecedents are known reachable.

### Handshake Acceptance

Use when spec/RTL defines a legal transfer event.

```systemverilog
property p_transfer_updates_state;
  @(posedge clk) disable iff (reset)
    valid && ready |=> state_updated;
endproperty
a_transfer_updates_state: assert property (p_transfer_updates_state);
```

Purpose: verify interface protocol behavior.

Guardrail: do not invent acknowledgement, ready, or latency semantics not present in the design requirements.

### Stability

Use when a value must hold under stall, done, or no-update conditions.

```systemverilog
property p_payload_stable_when_stalled;
  @(posedge clk) disable iff (reset)
    valid && !ready |=> valid && $stable(payload);
endproperty
a_payload_stable_when_stalled: assert property (p_payload_stable_when_stalled);
```

Purpose: verify required hold behavior and exercise low-risk state/data retention logic.

Guardrail: include the condition that requires stability; unconditional stability often over-constrains real RTL.

Completion-hold guardrail: after a done/finished flag is set, assert output stability only under the RTL's complete no-update condition. If completion logic can recapture from an accumulator, result, or selected producer on later cycles, assert that recapture/load branch separately and make the hold property conditional on no legal recapture branch firing.

Refinement rule: when proof, COI, or formal coverage is low despite proven top-level or controller checks, look for RTL-defined hold branches in active submodules: done/status holds after being set, state holds after terminal or last-input conditions, output/data registers hold when no update fires, and counter/index clear priority when clear and update can coincide. Prefer these narrow branch properties over speculative wide datapath equations.

Owner-local output rule: when reports identify a weak datapath or producer submodule that owns an output register, bind the checker to that owner and assert the complete local output-register contract: the update-enable equation, output hold when update is inactive, output load from the owner's computed next value when update fires, and ready/done hold in the documented idle or non-terminal condition. This owner-local hold/update/load set can move checker proof and formal coverage much more than equivalent top-level, sibling-controller, constant, or boundary-only checks that do not observe the register's actual update branch.

Network-output stability guardrail: for comparator, sorter, median, or selection outputs, do not assert `$stable(output)` from a subset of stable source lanes. Use stability only when the asserted source set covers every RTL input to the network for the relevant cycle and the output has no independent combinational selector, owner recapture, or registered-stage update path.

Vacuity guardrail: priority and coincident-event hold properties can prove even when the coincident antecedent is unreachable. Pair them with a feasible operational cover or treat them as correctness guardrails rather than non-vacuity evidence.

Maintenance guardrail: after thresholds are met and covers are fully reachable, do not add covers solely to accompany small hold/retention assertions. Treat assertion-only hold refinements as preservation checks; add a new cover only when a specific antecedent has become suspect or unobserved.

### Formula-Derived Data Integrity

Use when RTL defines capture, reorder, transform, or bit/byte lane mapping.

```systemverilog
property p_output_lane_matches_source;
  @(posedge clk) disable iff (reset)
    out[OUT_HI:OUT_LO] == src[SRC_HI:SRC_LO];
endproperty
a_output_lane_matches_source: assert property (p_output_lane_matches_source);
```

Purpose: verify datapath wiring, capture, reorder, or transform correctness.

Guardrails:

- derive indices from RTL generate formulas, parameters, or a repeatable calculation
- for top-level byte/lane reorders driven by generate loops or packed-array formulas, reconstruct the exact RTL index equation before asserting output slices; do not infer a byte order from signal names, endian intuition, or a few apparent boundary lanes
- cover representative boundary and middle lanes; do not hand-pick slices by intuition
- for boundary-selected datapath behavior, assert the boundary's control predicate and the selected data consequence together; do not rely on a boundary-value cover alone
- if shallow aliases do not express the user-visible datapath obligation, switch to capture-to-output or completion-bound data properties
- for comparator, sorter, median, or selection networks, first assert exact word/lane-to-network input wiring and adjacent registered stage captures, then assert the final output relation from the same RTL stage. A same-cycle formula is preferable when the RTL output is combinational from those staged operands.
- for sibling outputs from the same comparator, sorter, median, or selection network, exact same-cycle formulas over the RTL-selected operands are a clean structural baseline when each formula uses the correct lane mapping and stage timing. Treat them as correctness and COI/proof support, but do not over-attribute tiny metric differences to these formulas when every passing candidate already includes the same class of network checks.
- if common network formulas are shared by every clean candidate and prove without moving COI, proof, or formal coverage, keep them as correctness scaffolding and shift the next refinement to a candidate-unique structural gap such as owner-local state, boundary transition, or result capture.
- when cover reachability is already full and the remaining gap is structural coverage through replicated selection or pixel network owners, first make exact input wiring across all relevant replicated instances clean, then move to assertion-only equations over each replicated owner's adjacent final compare/select nodes before broad common-network output equations or output-pipeline capture checks. Relate every owner output to its own final internal nodes or computed result, and use adjacent capture checks only as supporting context; this is stronger structural evidence than stopping at replicated input wiring, checking only one replicated output owner, or adding output-bank maintenance relations. Add at most one precise pre-wrap or pre-terminal pipeline-alignment assertion when that branch explains the replicated-owner timing.
- in plateau rounds where all candidates are clean, cover reachability is full, and replicated-network variants differ only by tiny metric movements, treat common-network owner-output equations, adjacent pipeline-to-network alignment, and prior-cycle pixel/result capture formulas as neutral valid refinements unless reports show a clear directional metric effect. Keep the smallest precise assertion-only refinement and avoid broadening the network surface merely to explain candidate differences.
- for final output pipes fed by proven network results, a narrow assertion that the pipe owner's load inputs equal the immediate producer result signals can be a useful final-polish structural connector. Prefer it over another prior-cycle stage-to-network alignment variant only when reports show a slight COI/proof/formal movement and cover reachability stays full; otherwise treat both as neutral clean scaffolding.
- do not replace an exact network-output formula with a broader delayed-input or stability implication unless the RTL explicitly registers that delay and all intermediate owner stages are included. Stable inputs do not guarantee stable output when the asserted input set omits a legal update path or mismatches the network staging.

### Sparse Constant Structure

Use when RTL exposes generated constants, masks, or round constants whose fixed bits are directly defined by assignment formulas or lookup tables.

```systemverilog
property p_constant_sparse_fields;
  @(posedge clk) disable iff (reset)
    constant_bus[HI:LO] == '0 && constant_bus[BIT] == 1'b0;
endproperty
a_constant_sparse_fields: assert property (p_constant_sparse_fields);
```

Purpose: add low-cost structural obligations for sparse constant/control logic without asserting a wide transform result.

Guardrails:

- assert only fixed bit positions derived from RTL assignments, generate formulas, or tables
- split sparse fields into small upper/middle/lower properties instead of one wide constant equality when only sparse fields are invariant
- pair sparse constant checks with a terminal control property when the same module has a visible final round, done, ready, or output-valid condition

### Terminal Completion

Use when the design exposes done, ready, output-valid, or final-state behavior.

```systemverilog
c_terminal_completion_seen: cover property (
  @(posedge clk) disable iff (reset)
    final_state && output_ready
);
```

Purpose: demonstrate legal completion behavior and non-vacuity.

Guardrail: prefer requirement-visible terminal conditions over isolated internal-progress covers.

Formal coverage rule: if helper/control assertions repeatedly prove but top-level formal coverage remains low, add terminal or end-to-end relations that connect the helper-driven progress to architecturally visible output validity.

Control-terminal rule: for round/counter controllers, a terminal counter bit or final-state predicate should imply the documented completion transition, such as clearing the active calculation state and raising ready/done. Prefer this over speculative datapath-output equality when the datapath mapping is not fully derived.

## Covers And Non-Vacuity

Add covers for legal scenarios that demonstrate assertion antecedents and useful operation are reachable.

Baseline covers:

- post-reset operation using a reachable transaction, pulse, phase, or terminal event
- first transaction accepted
- stall/backpressure, when present
- boundary state or terminal counter reached
- output ready, done, or completion visible at the interface

Terminal cover rules:

- prefer final control state crossed with a producer/submodule ready or top-level ready signal
- use all-ready terminal covers only when each conjunct names a distinct requirement boundary
- avoid arbitrary status accumulation
- pair boundary covers with assertions that explain the boundary's control, state, or datapath effect
- prefer covers that improve covered-cover ratio without increasing unreachable covers
- when assertion families are already proven, prefer a smaller set of feasible operational covers over a larger reset/boundary cover set that trades small coverage movement for unreachable cover penalties
- when reset-state assertions are retained as correctness checks, do not add manual reset covers just to balance them; use post-reset address, counter, valid/invalid hold, pipeline-capture, or terminal scenarios for non-vacuity
- when all assertions prove but cover reachability is reduced only by reset-generated witnesses or preconditions, trim optional reset-only assertions/covers and keep a compact post-reset operational cover set: one progress pulse or accept event, one meaningful state/data update, and one terminal or done/ready event
- after trimming a reset-only source, keep post-reset covers feasible and behavior-specific: progress/decrement, clear-or-priority interaction, boundary wrap/underflow, status set/clear, and disabled-enable hold are better cover targets than reset release itself
- when adding helper or hold assertions to raise proof usage, keep the manual cover set small and require every added cover to correspond to an observed operational event
- when reducing unreachable cover sources, prefer a small feasible owner-local state-machine cover set: post-reset progress, one exact boundary transition, and one legal local state/load/hold outcome. Trim optional reset/default covers whose generated witnesses are unreachable instead of replacing them with broader boundary sequences.
- for hold/stability refinements, cover a reachable hold scenario such as status already set, terminal state retained, or data output stable while update is inactive; avoid covers that require two rare control events to coincide unless RTL or prior reports show that conjunction is reachable
- once proof, formal coverage, COI, and cover reachability targets are met, prefer assertion-only refinements for remaining structural gaps; avoid adding manual covers unless a specific uncovered antecedent is required for non-vacuity diagnosis
- when clean candidates are metric-equivalent and all covers are reachable, do not add covers solely to differentiate them; treat the cover set as adequate and move remaining proof/formal gaps into assertion refinement
- after full cover reachability, treat boundary or maintenance covers as saturated unless they diagnose a newly suspect antecedent. For remaining COI/proof/formal gaps, prefer assertion-only structural wiring, capture, or owner-local result checks.
- default-state or illegal-state maintenance assertions can reintroduce unreachable generated covers even when they prove. Use them only for explicit RTL recovery requirements or known reachable maintenance branches; otherwise prefer structural wiring or pipeline-alignment assertions that preserve full operational cover reachability.
- for selected phase/load/hold refinements, prefer next-cycle outcome covers that show the selected register loaded, the complementary register held, and any source counter/shift update; avoid covers that only name a selected phase sequence without the concrete branch result
- for display/output phase-delay or selected address-load refinements, keep manual covers small and reuse existing reachable phase/output-select events when they already establish non-vacuity. Do not add broad ACS/path-cost covers or extra phase sequences just to accompany assertion-only output-phase connectors.
- for counter/window controllers, a precise pre-terminal or pre-wrap boundary assertion plus a matching next-cycle outcome cover can improve reachability when formula-only and state-machine-only variants already prove. Keep the predicate and next-state effect exact; do not add broad boundary covers that only name the boundary value.
- for configurable counters, cover one feasible post-reset decrement/progress event, one exact zero-boundary wrap or underflow outcome, and one level/status set or clear outcome when reachable. If a generated witness or precondition cover remains unreachable, keep the proven branch assertion but do not add broader complete-checker or reset-heavy covers to compensate.
- for clear-dominated counter/status updates, use one feasible clear-priority registered-update cover that observes the next zeroed state/output when non-vacuity matters. Avoid coincident status-priority or rewind-clear covers unless the coincident branch is independently reachable.
- for bus-to-FIFO bridges, cover the bus-visible accept/strobe first, then cover at most one FIFO owner-local boundary outcome whose enable is driven by that strobe and whose next counter/pointer advance or blocked update is already asserted. Avoid standalone FIFO full/empty covers when the parent transaction that reaches that FIFO instance is not covered.
- for bus-to-FIFO bridges, if one direction's owner-boundary cover is unreachable while the opposite direction's parent-strobe outcome is covered, keep the reachable direction as the non-vacuity witness and defer the unreachable direction until a parent-visible fill/drain path is covered. Do not add broader full/empty covers to compensate for an infeasible owner-boundary antecedent.
- for serial or I2C-like protocol engines, cover a shallow local state transition only when the same predicate is proven by a branch-exact assertion and a parent-visible command or configuration write can reach it. Exact mode/status/output-mux checks may use a small cover set over legal mode or command settings, but covers that name local reset/default, idle/start, ack/nack, or response states without the concrete next-cycle state/data effect are non-vacuity risks.

Anti-patterns:

- reset-release-only covers or reset-conditioned input-value covers can be unreachable in formal harnesses; prefer covers whose event is reachable after reset has already established the start state
- reset proof does not establish operational non-vacuity
- reset-only assertion/covers can be a net negative after reset correctness is already established; do not keep them solely to increase assertion count when they create unreachable generated covers
- formal-coverage-oriented reset or boundary covers can be counterproductive when they increase unreachable generated covers; add a behavioral assertion for the boundary effect, then cover a reachable post-reset operation that exercises it
- boundary/control alias assertions by themselves may prove cleanly while contributing less proof usage than causal state-update obligations
- broad complete-counter checkers and sparse reachability covers can both be valid but lower-value than exact next-count, boundary underflow, clear/set priority, and level/status flag set/clear branch assertions when reports show the counter logic is the weak structure
- level/status priority variants that require a coincident set and rewind-clear branch can be valid assertions but poor non-vacuity evidence when their generated witnesses are unreachable and proof/formal metrics do not improve; prefer a reachable clear-priority registered-update relation in that case
- top-level terminal or sibling-controller checks may give only incremental metric movement when the unexercised logic is in a producer/preprocessing submodule; add local hold/update/clear-priority obligations at the weak submodule boundary before adding more shallow top/control aliases
- boundary, padding, constant-formula, or cover-assisted candidates that avoid the report-weak output-register owner can remain valid yet leave top-level proof/formal coverage near the prior plateau; prefer the owner-local output hold/update/load contract before adding more checks in already well-covered sibling modules
- narrow round-input or absorb-slice checks can be correct but may move coverage less than a proven owner-local output-register contract; use them only when reports show the round-input mux remains the actual weak structure
- cover-assisted submodule reachability by itself may improve non-vacuity but still leave top-level COI and proof low unless tied to parent-visible handshakes, terminal signals, or data transfer
- cover-assisted latency, sign/format, or boundary checks can be valid but lower-value when they skip the recurrence/source registers that create the downstream data; use them as neutral non-vacuity support after the source next-value, update, hold, and output-capture contract is in place
- terminal or end-to-end covers in long-latency traceback/decoder designs can be misleading early targets when shallow phase and pipeline antecedents are not yet established; first cover reachable phase enables, adjacent stage captures, selected loads, and one-step output-select events
- when short local pipeline-chain assertions improve proof/formal coverage, keep the manual covers unchanged or minimal; avoid adding reset-only covers for output clearing unless reset behavior itself is the target gap
- after display/output phase connectors prove, simple write-data handoff aliases, producer-consumer port aliases, top-output aliases, or extra phase-delay anchors can be valid correctness scaffolding but low-value optimization targets if proof/formal coverage falls back to the prior plateau. Prefer a distinct producer or encoder branch equation when it uniquely reaches branch behavior with directional proof/formal movement; otherwise bind to the traceback/output owner and check the actual output/write-enable register handoff plus selection-specific local load, clear, or hold behavior.
- reset-heavy or deep helper-controller cover-heavy refinements can remain valid but still introduce unreachable generated covers and residual top-level proof/formal gaps; use them only after the relevant branch antecedents are known reachable and connected to parent-visible continuity
- selected-phase sequence covers that omit the exact next-cycle load/hold outcome can be less useful than branch-exact outcome covers and may be unreachable even when the corresponding load/hold assertions prove
- FIFO boundary covers that require an internal read/write event without a covered parent strobe can be unreachable even when the FIFO flag/counter assertions prove; prefer a parent-strobe-to-owner-counter/pointer outcome cover or keep the assertion without claiming non-vacuity
- FIFO owner-boundary candidates can raise COI while lowering proof/formal usefulness when several boundary covers are unreachable; do not trade away reachable covers for extra FIFO directions or boundary cases unless each direction is tied to a covered parent-visible transaction path
- serial-engine local covers over reset/default, idle-to-start, ack/nack, response, or timeout states can be unreachable or mask a false transition predicate when they are not tied to a legal parent command and the exact branch priority; repair the assertion predicate before adding more local covers
- no-reset serial or SPI child checks must account for always-block priority before asserting STOP, READY, or HOLDING transitions. If a clock-level branch such as `!sck` precedes the state-specific branch, include the required clock level in the antecedent; otherwise a next-state assertion can fail even though the state name is correct.
- top-output byte/lane reorder assertions that are not strictly derived from the RTL generate/index formula can create counterexamples even while raising COI and formal coverage; treat those as correctness failures, not useful metric gains
- redundant progress covers over an already-covered path add noise
- stronger conjunctions are not automatically better
- prefer covers that show a meaningful legal behavior, not just a higher cover count

## Assumption Policy

Add assumptions only for explicit environment constraints.

- Name every assumption with `as_`.
- Assumptions should reference inputs or environment controls, not DUT outputs or internal state.
- Keep assumptions narrow and requirement-backed.
- Add matching operational covers so the constrained environment still permits legal transactions.
- If many covers become unreachable, first check for over-strong assumptions.

## Bind And Hierarchy Policy

Prefer a checker module connected through `bind`:

```systemverilog
bind target_module checker u_checker (
  .clk   (clk),
  .reset (reset),
  .valid (valid),
  .ready (ready)
);
```

Rules:

- every checker port must connect to an existing compatible signal
- internal signals may be exposed through bind ports when they are needed for requirement-backed checks
- document cross-hierarchy checker aliases in generation metadata
- when a bind connection uses a hierarchical expression, keep the checker port name aligned with the underlying RTL signal name when possible; avoid invented alias port names that automated metadata may classify as nonexistent RTL signals
- do not write only module-local internal properties when the requirement is externally visible; connect internals to requirement-visible boundaries
- choose bind scope around the weakest report-backed transaction boundary; a checker local to an active submodule should still connect its local progress to parent-visible accept, ready, done, or output-valid behavior
- if top-level or sibling-controller properties have plateaued, bind into the producer/preprocessing submodule that owns the hold/update branches and assert narrow state/status/data-retention behavior there before expanding to wide datapath or transform checks
- when the weak module owns a wide output register, keep the bind at that module and expose only the signals needed for the local contract: accept/calc or update enable, the registered output, the computed next-output value, terminal counter/phase, and ready/done. Do not move the same obligation to the parent unless the parent owns the register or the requirement is only visible there.
- when expanding bind scope into submodules, start with narrow 1-bit control/status, phase, and terminal obligations before binding wide datapath equations; wide internal datapath checks can dominate proof time without improving generated assertion quality
- for layered byte-to-bit or packet-to-serial controllers, bind at the transaction-level controller first when top-level proof/formal coverage is just below target; assert exact branch priority and continuity to the parent interface before moving to deeper bit-level phase coverage
- for bus bridges with FIFO and serial-engine children, keep the primary checker at the bus/front-end decoder until address decode, ready/strobe, register capture/hold, and direct status/data mirrors are clean. Add separate child binds only for one exact FIFO boundary branch or one serial-engine branch whose parent command path is already observed; do not combine front-end, FIFO, and serial-engine exploration in one broad checker when correctness or cover reachability is still open.
- for replicated pixel, comparator, sorter, or selection network blocks, bind at the network owner when the remaining report gap is structural coverage through that owner. Expose exact input lanes for each relevant replicated instance, adjacent registered captures, owner output signals, and the adjacent final internal compare/select nodes or computed values that drive those outputs. After replicated input wiring proves, assert adjacent final-node equations and owner-output equations across all replicated owners before broader common-network output relations; avoid single-owner output checks, sibling boundary/default-state checks, output-pipeline capture-only checks, or output-bank maintenance checks when full replicated owner wiring can preserve reachability and exercise more network logic.
- for small pulse/delay helper modules, prefer the operational pulse equation and reachable pulse cover; add reset assertions only when reset is reachable in that helper's formal context
- helper pulse checks are good proof-core connectors, but they do not replace broader requirement-visible obligations when formal coverage remains low
- For long-latency top-level controllers where terminal `done` or final-state antecedents are hard to reach, start with immediately clock-local pipeline and reset-release control obligations whose antecedents are covered in shallow proof. Defer terminal `done`, sticky-done, and final-state assertions until reports show those antecedents reachable.
- If multiple shallow active-cycle pipeline variants all prove with full cover reachability but leave COI, proof, and formal coverage unchanged, treat them as non-vacuity maintenance only. Do not keep adding equivalent pipeline variants when the target is structural or proof coverage.

## Refinement Strategy

When improving an existing SVA set, change the generated properties according to the behavior that is missing or weakly specified.

| Need | Preferred SVA response | Avoid |
| --- | --- | --- |
| failing property | repair semantics, reset polarity, timing, branch condition, or bit slice | hiding failure with assumptions |
| broad or complex property | split by mutually exclusive branches or shorten temporal distance | one large property for unrelated behavior |
| metric plateau with all assertions proven | add a small number of new low-cost control, pulse, hold, or terminal obligations in unexercised hierarchy | repeating the same assertion family or widening datapath checks |
| all candidates prove but COI is high while proof/formal coverage remain low | add complete next-state relations, result-capture, end-to-end completion, and branch-specific load/hold obligations tied to visible behavior | adding more reset, boundary, or shallow control covers to chase coverage |
| complete next-state relation proves but proof/formal coverage remains weak | decompose the relation into requirement-visible branch effects, especially selected load/hold, result capture, completion, and terminal status obligations | adding broader all-state restatements that prove locally but do not require more top-level behavior |
| recurrence-driven source or transform under-observed | assert RTL-derived next-value equations, enable update, disabled hold, output capture, and the immediate valid/data handoff to the consumer | starting with only boundary constants, long latency covers, or output formatting checks that bypass the source update contract |
| consumer transform weak after source contract proves | add narrow adjacent stage-register chains for data, coefficient, valid, or sign delay paths | many boundary constants, reset-only output checks, or wide arithmetic equations in one candidate |
| fixed-point arithmetic pipeline still weak | assert one registered accumulate, truncate, or rounding stage from its immediate operands | jumping straight to final signed output formatting or combining several arithmetic stages into one wide formula |
| arithmetic and rounding stages are clean but visible output remains weak | add the final sign/mode/format relation from delayed operands to the registered output | more coefficient-delay or slice-alias checks when the final output mux is the missing proof connector |
| comparator/sorter/selection network output remains weak | assert exact input-lane wiring into the common network, adjacent stage-register captures, and the final output formula from the RTL-selected stage | over-derived delayed-window or stability formulas that skip exact RTL staging or omit network inputs |
| comparator/median network formulas prove but boundary reachability remains lower | keep the exact same-cycle network formulas and add one precise pre-terminal boundary transition assertion with a matching reachable cover | replacing clean formulas with broad state-machine-only checks or attributing small metric differences to shared formula classes |
| comparator/median/pixel network structural gap with full cover reachability after replicated inputs prove | add assertion-only adjacent final-node equations inside every replicated network owner, then tie each owner output to those final compare/select nodes or computed result; keep adjacent capture and exact input wiring as supporting context | stopping at input wiring, checking only one replicated owner output, jumping first to broad common-network output equations or output-pipeline capture checks, adding output-bank maintenance relations, or adding new boundary/default-state covers just to vary an already fully reachable candidate |
| transform selector/control path remains weak | assert detector-result capture, offset/control-bit capture, and derived address or selector equations | adding more arithmetic slices or coefficient delay checks that do not observe the branch choice |
| selected mask datapath remains weak | assert source capture and masked-value capture using the already-proven mask signal | enumerating multiple mask boundary/default constants before the masked datapath relation is proven |
| proof usage remains weak after datapath/output checks | add valid-shift qualification or compact registered reset-output checks as late-stage connectors | adding them early as proof substitutes, or ignoring reduced cover reachability from reset-output generated covers |
| considering helper ROM/tree internals | keep helper-local binds as one risky minor and pair the round with known-fast parent-scope candidates | relying on helper-local ROM/tree assertions as the main optimization path under tight FPV timeouts |
| COI/proof gap remains around arithmetic operators | assert operator input wiring from proven pipeline operands and coefficients | binding into helper internals or asserting full operator arithmetic before input ownership is connected |
| downstream operator still weak after first operator wiring proves | assert the next operator's input wiring from the previous stage result and delayed operands | adding another endpoint latency/top-valid check or slice alias when operator ownership is the remaining proof path |
| clean metric-equivalent candidates with shared proven pattern classes | keep the smallest correct candidate, then target the next distinct report gap with a requirement-visible result-capture, end-to-end, or branch-specific obligation that reaches top-level behavior | claiming the shared pattern class explains metric differences or adding more module-local variants of it by default |
| long-latency decoder proof/formal gap after shallow phase checks prove | add branch-exact adjacent phase-selected address/write owner-load and complementary hold assertions before endpoint-only TBU/display captures | spending the next increment on shallow endpoint captures or phase aliases when the selected memory/write owner path is still unasserted |
| long-latency decoder COI improves from selection-to-memory data capture but proof/formal remain low | keep the adjacent data capture as a COI connector, then target narrow owner-input loads, result handoffs, and visible output-select checks one branch or owner at a time | adding more broad selector-to-memory variants and expecting them alone to close proof/formal coverage |
| high COI but long-latency decoder proof/formal coverage remains low after phase and memory-bank checks prove | add assertion-only display/output phase-delay selector, selected address-load, and adjacent output-mux handoff checks before broad datapath exploration | jumping from clean phase checks directly into wide ACS/path-cost properties or adding covers for already reachable phase events |
| display/output phase connector is clean but proof/formal coverage still needs movement | bind at the traceback/output owner and assert output/write-enable register handoff plus selection-specific local selected-load and non-selected clear/hold behavior | adding only display write-data aliases, another tiny phase-delay anchor, terminal/end-to-end checks, broad assumptions, or wide ACS/path-cost properties |
| traceback/output owner handoff is clean but proof/formal coverage still needs movement | refine exact local control branches: disable/reset state clearing, falling-selector reset behavior, selector-buffer capture, and one or two small selected/unselected next-state slices | broadening into many next-state cases, wide ACS/path-cost logic, or another upstream decoder-to-owner handoff when local branch coverage is the stronger report-backed target |
| TBU/local branch refinement proves clean but proof/formal coverage plateaus or regresses | keep at most one exact selected-output or next-state slice as maintenance, then target a different owner, branch family, visible handoff, or previously high-value local control branch | treating a promoted selected-output slice or additional next-state slice enumeration as proof/formal optimization without candidate-unique directional metric evidence |
| TBU/display cone has plateaued after clean local branch refinements | target a distinct top-level or producer-owner path with assertion-only capture, counter/status handoff, or branch-local output equations; use clean display input handoff aliases as secondary connectivity evidence | repeating TBU/display slices, relying on display input aliases as the main proof/formal path when a distinct producer owner is available, or jumping into memory internals without exact timing |
| late final-polish for producer-to-decoder or staged producer-consumer paths | prefer a distinct producer/encoder branch equation over simple port or output aliases when both are all-proven and the branch candidate shows stronger directional proof/formal movement; use the smallest visible producer-to-consumer handoff only when it crosses a new timing boundary | expanding top staging checks, adding covers, treating clean simple aliases as optimization once branch coverage exists, or attributing tiny all-proven differences to a pattern without candidate-unique report direction |
| ACS or path-cost network is tempting as the next structural target | split it into narrow ACS input wiring, selection/control capture, normalization branch, or a single state/lane path-cost owner assertion, and treat it as exploratory unless reports show better proof/formal movement than output-phase handoff checks | one candidate that captures validity, selection, normalization, and every path-cost lane across all branches, or assuming narrow ACS control will beat a clean display/output phase connector |
| endpoint capture checks prove but move proof/formal coverage only slightly | keep them as secondary shallow correctness checks and move the next refinement to the adjacent selected owner load, result handoff, or parent-visible output-select relation | treating TBU/display register captures as equivalent to the memory-bank or address/write owner load path |
| bus/front-end bridge with downstream FIFO or serial-engine risk | first prove APB-like local decode, ready/strobe generation, register capture/hold, and direct mirrors; then explore one downstream owner at a time through a parent-visible strobe or command handoff | starting with a broad child-module checker that mixes FIFO boundary counters, serial state transitions, and local state covers before the parent transaction path is clean |
| FIFO boundary candidate proves but structural metrics or reachability are weak | keep the smallest exact boundary assertion as maintenance, then target a parent-visible data/strobe handoff or a bus-strobe-driven owner-local counter/pointer update or block branch | adding more empty/full, pointer, or full/empty covers that are not reached from the bus transaction |
| FIFO owner assertions improve proof/formal but generated covers remain marginal | keep the assertion-first owner contract and remove or defer manual FIFO boundary covers; use later candidates to prove the missing fill/drain parent path before adding more boundary covers | discarding the useful owner assertions solely because cover reachability is not yet perfect, or compensating with broader FIFO covers |
| FIFO owner-boundary candidate has high COI but unreachable covers | keep only the covered parent-strobe-to-owner outcome, defer the unreachable direction, and move the next refinement to a safer owner or serial/control connector with feasible covers | treating high COI as success while adding more FIFO full/empty, pointer, or owner-boundary covers with infeasible antecedents |
| serial-engine child module needs a low-risk connector | assert exact local mode decode, status mirror, line-output mux, and drive-enable priority equations, with covers only for legal mode/command settings that are already reachable | jumping straight to deep idle/start, ack/nack, timeout, or response sequencing covers before command reachability and branch priority are proven |
| serial-engine local state assertion has a counterexample or shallow covers are unreachable | decompose the branch into config/mode gating, line-sampling condition, timeout/count predicate, default/priority order, and a single next-state outcome tied to parent command reachability | adding assumptions or more idle/start/ack/nack covers to force local state reachability |
| FIFO plus serial connector already drives high COI/proof/formal but has residual cover risk | try one narrow adjacent phase assertion at a time and compare against the prior owner-contract baseline; keep the increment only if candidate-unique reports improve the target metric | stacking APB-local decode and serial phase refinements in the same candidate, or keeping a phase increment that regresses proof/formal versus the prior major |
| counter-step branch has a counterexample under enable/default/branch priority | isolate and repair the exact counter timing first, or defer that family while pursuing independent selected owner-load or capture relations | mixing the failing counter-step family with otherwise clean structural increments or masking it with broader assumptions |
| direct memory-owner data assertions are tempting after adjacent handoffs prove | first assert exact synchronous read/write timing, address capture, write-enable priority, output-register load, and hold behavior as bounded local obligations | asserting returned memory contents or same-address write/read results as the main path when read latency, write-first/read-first behavior, or output timing is not fully proven |
| clean plateau across replicated network refinements | use the smallest assertion-only owner wiring, pipeline-alignment, or prior-cycle result-capture relation that is exact to RTL timing, then carry the residual structural gap forward | over-attributing tiny score differences to neutral valid variants or adding broader common-network/output-bank properties for final polish |
| final-polish clean/full-reachability candidates with metric-equivalent reports | keep the smallest correct assertion-only increment and record the residual proof/formal gap; only prefer an owner handoff or output-pipe input wiring relation when candidate-unique reports show directional COI/proof/formal movement | adding covers, assumptions, broad same-family equations, or claiming equivalent maintenance variants improved metrics without directional evidence |
| configurable counter proof/formal gap after all assertions prove | add exact computed next-count, zero-boundary wrap or underflow, clear/set priority, encoded-output update, and level/status flag set/clear branch assertions | broad complete-counter restatements or sparse reachability covers that do not exercise the priority and boundary behavior |
| configurable counter or mode-selected next-state plateau after output/status checks | assert each internal computed-next branch and the final mux/select relation before adding another status priority or hold-maintenance variant | treating level/status set, clear, and hold refinements as structural progress when reports show proof/formal coverage is plateaued |
| configurable counter plateau after computed branch and selected-next checks | stop repeating bridge variants; keep one exact mux/register or selected-output bridge only as maintenance, then carry the residual gap forward or target a distinct RTL owner, completion path, or result handoff | cycling among mux-to-register, zero-boundary, and encoded-output capture bridges when all are proven, fully reachable, and metric-identical |
| configurable counter maintenance variants are clean and metric-identical | classify level/status hold, set-preserves-decrement, enabled clear-from-zero, forward/rewind next-equality, and equivalent branch-equality refinements as neutral; keep only the smallest useful assertion-only correctness check and look outside the visible counter cone for the residual proof/formal gap | adding more same-family hold, branch-preservation, or next-branch-equality assertions after plateau |
| configurable counter branch/equality plateau but output handoff remains unobserved | assert the exact relation from the internal owner register or selected owner signal to the exposed output, using an invariant or enabled capture that matches RTL timing; for registered encoded outputs, compare the output to the prior captured selected value, not a current-cycle next expression | adding another decrement-to-zero boundary output check, forward/rewind branch-equality assertion, or same-cycle encoded-current-owner equality when those families are already fully reachable and metric-flat |
| clear-dominated counter/status branch needs non-vacuity | assert and cover the clear-priority computed-output and registered zero-update relation | replacing it with coincident status-priority or rewind-clear maintenance variants that reintroduce unreachable covers without proof/formal movement |
| level/status flags share the same RTL no-update hold branch | assert the shared hold branch once over the retained flags under the exact no-set/no-clear predicate, and add a cover only when the antecedent is a non-vacuity concern | splitting into redundant per-flag hold variants or replacing the shared hold with another branch-equality check when metrics are already flat |
| counter cleanup reaches full cover reachability but loses structural metrics | keep reset-only cleanup, then add a precise clock-enable-disabled hold assertion covering the gated counter/status registers | relying on boundary-only or sparse cleanup assertions as proof/COI/formal substitutes |
| clean configurable-counter plateau with identical metrics | keep the smallest exact assertion-only counter/status maintenance increment, record the residual proof/formal gap, then target a distinct report-backed structural proof gap outside the saturated counter branch, enable, encoded-output, or status-retention cone | over-attributing equal-score binary/encoded-output or level/status refinements, adding more same-family counter variants, or adding covers after reachability is already full |
| non-vacuity cleanup improves reachability but structural metrics drop or stay flat | preserve the cleanup when it removes unreachable reset/default cover sources, then make the next candidate target a separate COI/proof gap with owner-local state, load/hold, or result-capture assertions | treating full cover reachability from cleanup as proof, COI, or formal-coverage improvement |
| shared proven reset and causal-next-state classes but uneven proof/formal coverage | choose the candidate that covers more complete branch context and adjacent pipeline captures, then make the next refinement a distinct data/result relation | attributing the difference to the broad pattern class itself or dropping branch/default/hold cases to reduce assertion count |
| shallow observation only | add requirement-backed state, datapath, or output relation | aliases that do not express an obligation |
| weak progress/completion check | add causal next-state, capture-to-output, or terminal completion property | only local counter/control checks |
| sparse baseline or first optimization round | add complete top-level next-state, read/write mapping, status mapping, and visible completion contracts before deep phase sequencing | starting with many local phase checks that do not yet connect to top-level behavior |
| weak non-vacuity | add post-reset operational covers and feasible terminal covers | impossible conjunctions or broad assumptions |
| all assertions proven with reset-only unreachable covers | remove optional reset-only assertions/covers and use a small feasible post-reset operational cover set | adding more reset checks or broad boundary covers to compensate |
| datapath uncertainty | derive index/transform from RTL formula and check representative lanes | hand-picked slices |
| sparse constant/control structure | assert only RTL-derived fixed constant fields and terminal control transitions | wide output reorder or byte-lane equality guessed from apparent ordering |
| helper-module vacuity | keep pulse/equation checks and remove reset-only helper assertions when reset reachability is not supported by reports | adding reset checks to every bound helper by default |
| weak submodule proof/COI with clean top checks | add RTL-derived hold/stability properties for status, state, output data, and clear-over-update priority at the local owner of those registers | adding more top-level aliases or terminal covers that do not observe the weak submodule branches |
| counterexample in branch or completion-pulse assertion | rederive the branch from RTL defaults, priority order, reset/clear/enable gating, and registered next-cycle timing | same-cycle equations for registered flags or branch conditions that ignore default assignments |
| counterexample in completed-output hold refinement | replace the broad hold with selected load/hold and legal recapture properties derived from the full completion/update branch set | asserting output hold merely because one update phase or pulse is inactive |
| counterexample in boundary-selected datapath preservation | replace the inferred preservation rule with branch-specific selected load/hold obligations derived from phase, pulse, boundary bit, enable, and computed-next-value logic | assuming a zero/even/boundary input bit means an accumulator, output, or owner register must hold |
| weak producer output-register proof/formal coverage | bind to the register owner and assert update-enable, output hold without update, output load from computed next value on update, and idle ready/done hold | spending the round on sibling padding boundaries, constant formula bits, or extra covers when the weak owner remains mostly unobserved |
| residual proof/formal gap with valid but unreachable covers | replace reset-heavy or helper-cover-heavy refinements with exact transaction-controller branch timing tied to parent-visible continuity | adding more deep helper covers or reset assertions whose generated witnesses/preconditions are not reachable |
| long-latency terminal antecedents unreachable | replace early terminal/done/sticky checks with shallow local pipeline or stage-register update properties, then reintroduce terminal checks only after reachability evidence exists | using final-state or sticky-done assertions as the first optimization step in a long computation |
| counter or phase property has a counterexample | rederive the exact RTL enable, default assignment, priority, branch override, wrap/underflow, and registered timing before adding structural coverage refinements | treating the failing counter/phase branch as a coverage opportunity or repairing it with broader assumptions |
| shallow active-cycle variants plateau | record them as safe maintenance checks and move the next refinement to a distinct reachable structural branch or owner-local update | adding more equivalent delay/pipeline variants to chase COI or proof coverage |
| selected phase/load/hold assertions prove but covers are unreachable | keep the branch-exact assertions and replace broad phase-sequence covers with next-cycle outcome covers for selected load, complementary hold, and source progress | covering a selected phase sequence without proving the concrete branch result is reachable |
| post-threshold residual COI or vacuity gap | add assertion-only structural refinements over already-proven owner-local logic, or remove/avoid new manual covers | adding covers that reduce reachability after the target thresholds are already met |
| post-threshold maintenance with all covers reachable | add the smallest assertion-only hold, retention, or explicit control-bit clear property at the requirement-visible owner | moving to deeper helper register holds when the top-level proof/formal margin is the remaining risk |

Each refinement should map to a requirement, explicit RTL invariant, or previously identified weakness in the SVA set.

## Final Checks

Before completing generation, verify:

Correctness:

- every assertion maps to a requirement, RTL invariant, or known weakness in the SVA set
- reset polarity and implication timing match RTL
- every `$past` comparison is guarded by a previous-cycle reset-valid condition when reset release can be the first active sampled cycle
- no invented protocol or latency requirement
- assumptions are explicit and do not constrain DUT outputs/internal state
- when candidate families are otherwise equivalent and all assertions prove, prefer the one with higher proof usage and full cover reachability over a larger or more speculative cover set
- if every clean candidate uses the same proven pattern classes, do not add more of that class by default; use report gaps to choose between end-to-end result capture, feasible operational covers, or narrower branch obligations
- if a candidate improves proof/COI/formal coverage by adding local hold/stability properties, verify that the improvement comes from RTL-owned hold/update branches and not from unreachable priority antecedents alone
- after all target thresholds are met, treat tiny score or COI differences between clean assertion-only candidates as maintenance evidence, not a reason to add broader properties; preserve static metadata cleanliness and avoid new covers
- for post-threshold maintenance rounds, favor sticky-state or terminal-hold assertions that do not add manual covers, assumptions, or new environment restrictions; these can preserve target metrics while avoiding new vacuity sources
- when multiple post-threshold assertion-only candidates all preserve proven status and full cover reachability, prefer requirement-visible top-level command/control hold or load obligations over redundant status-bit invariants; treat equal metrics as evidence to keep the smallest clear behavioral increment
- repeated clean post-threshold or metric-equivalent rounds are maintenance evidence: continue with assertion-only, requirement-visible refinements unless a new report gap points to a different hierarchy, datapath relation, or antecedent reachability issue
- if post-threshold candidates are effectively metric-equivalent, keep the smallest assertion-only increment that preserves proven status and cover reachability; do not widen the behavioral surface just to differentiate candidates
- if clean, full-cover candidates all share the same proven pattern classes while proof/formal coverage remains low, treat covers as saturated and avoid adding more same-family module-local checks; require the next increment to force a parent-visible completion, result-capture, or branch effect, or record the residual gap explicitly
- after repeated long-latency rounds where only shallow pipeline checks remain promotable and all structural metrics stay flat, record the residual COI/proof/formal gap explicitly. Do not describe equivalent active-cycle variants as optimization of structural coverage.
- When a long-latency design can only promote trivially reachable local pipeline checks under the available FPV limits, keep those checks small and report the evaluation limit as a generation constraint. Avoid compensating with assumptions or unreachable terminal covers.
- In evaluation-limited rounds with flat structural metrics, choose the smallest proven and reachable maintenance candidate. Do not add environment assumptions, artificial reset sequencing, or speculative terminal obligations solely to make stronger properties appear provable.
- A candidate with 100% proven assertions and full generated-cover reachability but near-zero structural coverage is a maintenance candidate, not a coverage-improving candidate. Future generation should only expand it with a report-supported reachable branch or local owner update.
- In timeout-prone long-latency designs, keep at least one known-fast anchor candidate in each round, such as an immediately clock-local pipeline update. Explore riskier variants only in the other minors so the round can still promote.
- When remote runtime variance causes occasional missing reports, use two known-fast maintenance candidates and reserve only one candidate for riskier exploration. This preserves a clean fallback while still allowing limited exploration.
- If all three known-fast candidates complete with identical scores and flat structural metrics, prefer the first/smallest candidate and carry the residual coverage gap forward rather than adding same-class variants.
- In final polish rounds for a timeout-limited design, a stable all-proven/full-reachability maintenance result is acceptable evidence to stop at the configured major limit, provided residual COI/proof/formal gaps are reported explicitly.
- in a final polish pass, when clean full-cover candidates are metric-equivalent and only residual proof/formal gaps remain, do not add another same-class module-local assertion or cover solely to create variation; keep the smallest correct set and document the residual gap unless a new RTL-derived requirement-visible relation is available
- when comparing clean post-threshold candidates, prefer requirement-visible disabled-write holds, sticky flag retention, or explicit control-bit clear checks over deeper helper hold assertions if the helper checks prove but reduce top-level proof/formal margin
- for final-round polishing, a single owner-local computed-output load assertion can still improve COI/proof over pure sticky-ready or sticky-done checks; prefer it only when the computed next value is an RTL signal in the same owner module and prior rounds have already proven the owner-local contract
- when all assertions prove but proof/formal coverage remains just below target, check whether the candidate added valid reset or deep helper covers without parent-visible continuity; prefer the smallest exact branch-timing refinement that preserves full cover reachability
- in long-latency decoder or traceback refinements, distinguish adjacent phase-selected address/write owner-load assertions, TBU owner-input loads, display/output phase-delay selectors, selected address-load pairs, and endpoint captures. Prefer the output-phase handoff or adjacent owner-load path when reports show larger proof/formal movement; keep TBU owner-input loads and endpoint captures as secondary shallow evidence unless they are the only reachable owner relation.
- after a display/output phase connector is established, verify whether the candidate uniquely observes the traceback/output owner's registered output and write-enable handoff and the local selection behavior that drives those registers. If it does and reports show proof/formal movement with high cover reachability, prefer it over clean display write-data aliases or phase-delay anchors; keep the aliases as neutral scaffolding unless they show candidate-unique movement.
- after a traceback/output owner handoff is established, verify whether the candidate reaches exact TBU-local branch behavior rather than only the upstream decoder handoff. Prefer branch-exact disable reset, falling-selection reset, selector-buffer capture, and small next-state slices when reports show they move proof/formal coverage; keep clean decoder-to-owner handoff checks as secondary connectivity evidence unless they show stronger candidate-unique movement.
- in late final-polish for producer-to-consumer decoder paths, compare the differentiator against already covered top staging: prefer a distinct encoder/producer branch over simple port or output aliases when the branch uniquely reaches a different RTL branch and reports show stronger proof/formal direction. Compact top-staging, producer-consumer alias, and top-output alias restatements are clean maintenance unless they expose a new owner, branch, or timing boundary; keep the residual proof/formal gap explicit when all candidates prove but alias candidates remain lower.
- if a counter-step or phase-counter assertion has a counterexample and the RTL uses default assignments, enable gating, or branch overrides, do not combine that suspect counter family with unrelated structural increments in the next candidate. Rebuild the exact timing/priority predicate first or move to a clean independent owner-load path.
- for completed-output stability, verify the antecedent excludes every RTL branch that can legally recapture or reload the output; pair any selected load branch with the complementary non-selected hold instead of asserting a global hold from an inactive phase alone
- when a complete local state relation proves but contributes less proof/formal coverage than narrower alternatives, treat it as correctness evidence only; select future refinements by the report gap and by whether the obligation reaches visible completion, result capture, or owner-local load/hold behavior
- for configurable counters, verify that the computed next-count equation, clear/set priority, zero-boundary wrap or underflow, encoded output update, and level/status flag set/clear rules are separately checked before accepting a broad complete checker as sufficient structural evidence
- for counters or mode-selected state machines with internal computed-next branches, verify that separate branch equations and the final mux/select relation are checked before classifying additional output/status priority or hold assertions as structural progress
- when all configurable-counter candidates prove, keep full cover reachability, and have identical metrics, classify encoded-output capture tweaks, next-state restatements, and level/status retention refinements as neutral unless a candidate-unique family shows report-backed movement. Prefer the smallest correct increment and direct the next generation step to a different structural proof target.
- after computed-next branch checks are already in place, treat mux-to-register, zero-boundary, and selected branch-to-encoded-output bridge refinements as a saturated family when they are clean, fully reachable, and metric-identical; do not add another bridge variant unless it observes a distinct RTL owner or branch not already covered
- when set-preserves-decrement, enabled clear-from-zero, or forward/rewind next-equality counter refinements are all-proven, full-reachability, and metric-identical to other clean counter candidates, treat them as neutral maintenance and record the residual proof/formal gap instead of expanding the same visible counter logic
- when decrement-to-zero and branch-equality counter refinements plateau but a candidate-unique internal-owner-to-output handoff shows proof/formal movement with full reachability, prefer that handoff relation as the next structural increment and keep additional boundary/equality variants neutral
- for Gray-coded or otherwise encoded counter outputs, verify whether the output is registered. If it is registered, the property must use the captured prior selected next value or registered owner relation; a same-cycle equality between the current encoded output and a current combinational next expression is a timing bug and should be decomposed into next-value, selected-mux, and registered-capture obligations.
- when a shared level/status no-update hold branch proves with full reachability and branch-equality variants produce identical metrics, keep the shared hold as a valid maintenance assertion and classify the equality variants as neutral unless they observe a distinct RTL owner or branch.
- when a clear-priority registered-update candidate preserves full reachability but status-priority or rewind-clear variants introduce unreachable generated covers with no proof/formal movement, prefer the clear-priority relation for non-vacuity and treat the coincident variants as neutral correctness checks at most
- before accepting comparator/sorter/selection network properties, verify that the asserted output formula uses the exact RTL lane order and stage timing. Treat any counterexample from a delayed-window or stable-input implication as a staging/formula error to decompose, not as a reason to add assumptions.
- when all comparator/median candidates pass and differ only slightly, treat exact same-cycle network formulas as a shared clean baseline. Attribute any small reachability gain only to a candidate-unique, report-supported boundary assertion/cover, and keep the conclusion neutral if the metric delta is tiny.
- when a clean candidate improves COI/proof/formal coverage only slightly while preserving full cover reachability, check whether the differentiator is assertion-only owner wiring or capture logic. Prefer that structural increment over metric-equivalent boundary or maintenance candidates, but describe the gain as slight unless reports show a larger movement.
- when comparing clean replicated-network candidates, prefer the one that widens assertion-only owner wiring through adjacent final-node equations across the replicated instances and preserves full cover reachability. Treat common-network output-final-node relations or output-pipeline capture checks as neutral scaffolding when they are clean but do not target the replicated owner gap; treat default-state or maintenance assertions that add unreachable generated covers as vacuity risk unless they are required recovery behavior.
- when a cleanup candidate reaches full cover reachability by removing reset/default unreachable sources, verify whether COI, proof, or formal coverage also improved before calling it structural progress. Non-vacuity cleanup is useful, but it can trade off structural metrics and should be followed by a distinct report-backed structural refinement.
- for configurable counter cleanup, verify that reset-only removal did not drop structural coverage; if it did, prefer one exact disabled-enable hold over the gated register set plus feasible post-reset covers before adding more boundary-only assertions.
- when all final-polish candidates are all-proven, full-reachability, and metric-equivalent, avoid assigning causality to the selected variant unless a candidate-unique assertion family has report-backed movement beyond noise. Prefer the smallest precise assertion-only increment and record the remaining COI/proof/formal gap instead of adding covers, assumptions, or broader same-family equations.
- when final configurable-counter candidates only exchange level/status hold, branch-equality, or encoded-output maintenance assertions and all reports remain identical, treat those differences as neutral. A selected hold-style maintenance assertion is a minimal correctness increment, not evidence that same-family maintenance improved proof or formal coverage.
- in final-polish comparisons, distinguish immediate owner input-wiring checks from prior-cycle stage-alignment variants. If both prove and all covers remain reachable, attribute only slight structural improvement to the immediate owner wiring when the reports show it; otherwise keep the variants neutral and avoid expanding the assertion surface.
- for APB-like bus bridges, verify that a front-end-local candidate is treated as a low-risk anchor, not the final optimization path, when it proves local decode, ready/strobe, register capture/hold, and direct mirrors with feasible covers but leaves proof/formal coverage flat. Treat FIFO owner-boundary checks as positive structural refinements only when tied to parent-visible strobes, immediate owner counter/pointer effects, and reachable boundary covers; high COI with unreachable FIFO covers is a guardrail, not a reason to add more FIFO boundary cases. Treat exact serial-engine mode/status/output-mux checks as a safer child-module connector when they preserve cover reachability, but keep deeper serial state/covers high risk until branch priority and parent command reachability are proven.
- For no-reset SPI/serial child engines, branch-exact owner-local load checks can be stronger structural increments than repeating parent readback/status checks. When the idle launch branch assigns a request word, mode, direction, length, and chip-select in one owner block, assert one exact next-cycle capture relation with an `o_sck`/state-priority guard and a feasible launch cover before moving to deeper shift/ready behavior. Treat parent READ_CONFIG or wait-idle return checks as clean secondary candidates if the child owner-load candidate shows larger COI/proof/formal movement.
- After a no-reset SPI/serial child idle-launch capture proves, the next useful structural increment may be the continuous-transfer restart branch at READY or HOLDING. Use the exact RTL owner predicate, including `o_sck` and `!o_busy && i_wr`, and split speed-dependent datapath equations inside the assertion rather than asserting a speed-independent word/length formula. Prefer READY restart over simple HOLDING hold when reports show larger COI/proof/formal movement and covers remain reachable.
- For no-reset serial child completion branches, an output-word capture check can be the final visible connector after launch and restart branches prove. Guard it with the exact READY completion predicate and use the prior sampled mode to split serial versus quad input packing into `o_word`; do not reuse the same formula across modes or omit the `o_sck` priority guard. Treat simple hold branches as clean fallback candidates when the output-word capture is too deep, but prefer the capture when it proves and moves COI/proof/formal coverage.

Signal validity:

- every referenced signal exists and is in scope
- bind connections are width-compatible
- cross-hierarchy aliases are recorded
- bit/byte slices are formula-derived
- boundary-bit datapath assertions use the RTL's selected branch and computed next value, not an inferred no-op rule

Generation intent:

- each new assertion/cover has a stated behavioral purpose
- refinements target a concrete missing or weakly specified behavior
- causal, data, or terminal obligations are preferred over shallow aliases when behavior must be constrained

Vacuity:

- important antecedents have feasible covers
- reset-only properties are not counted as operational non-vacuity
- optional reset-only assertions/covers are removed when their generated witness/precondition covers are the only unreachable items and reset correctness is already checked elsewhere
- terminal covers are legal, requirement-visible, and do not add avoidable unreachable covers
- in long-latency traceback, decoder, or staged recovery blocks, terminal/end-to-end obligations are not used as the first refinement unless their antecedents are already reachable; shallow phase and adjacent pipeline relations are checked first
- if all assertions prove and cover reachability is full but formal coverage remains low after several rounds, report the residual formal gap explicitly and avoid adding high-cost datapath assertions without new requirement evidence
- for phase-selected load/hold properties, every manual cover should either demonstrate the exact next-cycle branch outcome or be removed as speculative sequence evidence
- for bus/FIFO/serial bridge candidates, every internal boundary or local state cover should demonstrate a concrete next-cycle outcome reachable from a parent-visible command, strobe, or register setting; otherwise remove the cover or demote it to a diagnostic, not non-vacuity evidence
