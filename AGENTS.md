# AGENTS.md

Guidance for Codex agents working in the EvoSVA repository.

## Project Introduction

EvoSVA is an agentic SystemVerilog Assertion generation/evaluation framework.

- Generate SVA from RTL and design requirements.
- Evaluate with local static checks and NICE-hosted Cadence JasperGold FPV.
- Download FPV, formal coverage, checker COI, and checker proof reports.
- Use report analysis to improve `.codex/skills/sva-gen/SKILL.md` across rounds.

## Evolution Workflow

Default target: **10 major rounds x 3 minor attempts = 30 evaluated candidates**.

- Versions:
  - `v0`: baseline/seed assertions.
  - `vX.1` ... `vX.3`: three independent minor candidates for major `vX`.
  - Best promotable minor becomes `v(X+1)`.
  - Stop after `v10`, or earlier only if no promotable candidate exists.
- Before first generation:
  - Analyze RTL/spec once with the requirements agent.
  - Store reusable design facts and requirement pool in initial iter metadata.
- For each major `v0` ... `v9`:
  1. Prepare three diverse minor candidates.
  2. Select targets from requirement pool plus current report gaps.
  3. Generate each minor with distinct requirement/style/metric strategies.
  4. Evaluate every minor with local static checks and NICE JasperGold FPV.
  5. Analyze `fpv`, `formal_coverage`, `checker_coi`, and `checker_proof` reports.
  6. Score all candidates.
  7. Promote the best promotable minor to the next major version.
  8. Update `SKILL.md` with reusable, report-backed guidance.
  9. Update history with all three attempts and the promoted candidate.

## Requirements Analysis

- Full RTL/spec analysis is design-level initialization, not per-round or per-minor.
- First pass must extract/store:
  - Design facts: clock/reset, interfaces, hierarchy, state, counters, datapaths, status flags, handshakes, open questions.
  - Atomic RTL/spec obligations with class, kind, candidate signals, sources, and metric target hints.
  - Risky/unsupported obligations to avoid unless later report evidence justifies targeted re-analysis.
- Later rounds reuse the pool and combine it with:
  - Current major `report.json`.
  - Round `skill_evidence.json`.
  - Updated `SKILL.md`.
  - Current diversity strategy.
- Rerun requirements analysis only when:
  - RTL or spec changed.
  - Requirement pool is missing, incomplete, or inconsistent with RTL.
  - JasperGold/report analysis raises a semantic question not resolvable from the pool.
  - Targeted re-analysis is needed for a failing branch, hierarchy owner, signal timing relation, or open question.
- Targeted re-analysis updates only relevant entries; do not replace the whole pool without cause.

## Round Procedure

Per minor attempt:

1. **Select targets**: use the requirement pool, current major feedback, and diversity strategy. Do not rerun full requirements analysis unless required above.
2. **Generate SVA**: follow `.codex/agents/generator.md` and `.codex/skills/sva-gen/SKILL.md`.
3. **Evaluate**: follow `.codex/agents/evaluator.md`.
4. **Analyze reports**: follow `.codex/agents/report_analysis.md`.
5. **Record**: update `iter.json`, write `report.json`, compute NICE syntax rate, FPV Proven/Total diagnostics, and score.

After all three minors:

1. **Select**: highest-score evaluable minor. Tie-breakers: checker proof, formal coverage, checker COI, NICE syntax rate, assertions proven, FPV pass rate, then lower assertion count.
2. **Promote**: copy best SVA to `<design>.v(X+1).sva`; copy matching bind file.
3. **Update skill**: `.codex/agents/skill_extractor.md` updates `.codex/skills/sva-gen/SKILL.md` with reusable guidance only, comparing promoted and non-promoted candidates from the same round.
4. **Update history**: record all attempts, scores, FPV status, promoted version, and best metrics in `sva_flow/history/<design>.history.json`.
5. **Continue**: use the promoted major as base until `v10` exists.

Promotion does **not** require all assertions proven. Record failing/undetermined assertions through FPV Proven/Total diagnostics and report analysis.

## Orchestration Script

Use `sva_flow/scripts/iterate_sva.py` to keep the 10x3 loop consistent. It prepares attempt metadata and automates evaluation, report parsing, scoring, selection, promotion, and history updates after candidate SVA files exist; it does not replace Codex generation.

Prepare a round:

```bash
cd sva_flow
python3 scripts/iterate_sva.py <design> --base-major 0 --prepare-only
```

Evaluate and promote:

```bash
cd sva_flow
python3 scripts/iterate_sva.py <design> --base-major 0 --config config/nice.json --remote-timeout 1800
```

Repeat prepare/generate/evaluate from current `best_version` until `v10`.

## Diversity Strategy

Orchestrator chooses a runtime strategy for each minor and must diversify across requirement class, property style, and report-driven metric target.

- Requirement focus: reset, interface protocol, data integrity, counter/state bounds, FSM transition, boundary condition, error/status behavior.
- Assertion style: invariant, single-cycle transition, bounded latency, end-to-end data property, assume/guarantee split, cover-assisted non-vacuity.
- Scope: black-box interface, bind wrapper with internal state, module-local checker, hierarchy-focused checker.
- Metric target: checker COI, checker proof, formal coverage, non-vacuity, correctness.
- Report response: fix cex/undetermined, reduce unreachable cover, strengthen proof-core usage, increase COI, add boundary covers.

## Skill Evolution

- Skill updates are round-level, not per-candidate.
- Use round evidence when available: `sva_flow/log/<design>.vX.skill_evidence.json`.
- Skill extractor must use all three candidates:
  - Promoted: reusable patterns that improved correctness, COI, proof, coverage, or non-vacuity.
  - Failed/non-promoted: reusable anti-patterns and guardrails, especially cex/ar_cex/error, undetermined proofs, unreachable covers, low COI, proof/COI plateaus, missing reports, over-broad assumptions.
  - Non-promoted but valid: neutral unless they expose a generalizable gap.
- Do not update `SKILL.md` from one candidate when round evidence exists.
- Do not store case-by-case skill memory.

## Evaluation

Local static check:

```bash
cd sva_flow && python3 scripts/evaluate.py <design> <version>
```

- Checks syntax heuristics, bindability, signal validity, requirement coverage, non-vacuity hints, and style.
- Run before NICE.

NICE JasperGold FPV:

```bash
cd sva_flow && python3 scripts/run_nice.py <design> <version> --config config/nice.json
```

- Uploads configured `fpv.tcl`, RTL, SVA, bind files, and filelist.
- Remote command: `module load lic jasper && jg -no_gui fpv.tcl`.
- Reports directory: `sva_flow_nice/<design>.<version>/reports/`.
- Expected reports:
  - `<design>.<version>.fpv.rpt`
  - `<design>.<version>.formal_coverage.rpt`
  - `<design>.<version>.checker_coi.rpt`
  - `<design>.<version>.checker_proof.rpt`

## Scoring

Higher score is better.

```text
score = 0.10 * syntax_rate
      + 0.20 * checker_coi_norm
      + 0.35 * checker_proof_norm
      + 0.35 * formal_coverage_norm
```

- `syntax_rate`: `(assertions sent to NICE/JasperGold after local static check - assertions removed for JasperGold syntax/elab/bind errors) / assertions sent to NICE/JasperGold after local static check`.
- `fpv_assertion_pass_rate`: `proven assertions / total assertions`; diagnostic/history only, not in score.
- `checker_coi_norm`: top-instance checker COI percent / 100.
- `checker_proof_norm`: top-instance checker proof percent / 100.
- `formal_coverage_norm`: top-instance formal coverage percent / 100.
- `cover_reachability`: `covered covers / total covers`; diagnostic/history only, not in score.
- If a JasperGold syntax/elab/bind error cannot be mapped to a removable assertion, set `syntax_screen_complete=false` and record `syntax_rate` conservatively, not as clean `1.0`.

Candidate is evaluable/promotable when:

- NICE/JasperGold syntax screening completes after removing mapped syntax-failed assertions.
- NICE reports are available.
- At least one syntax-surviving assertion exists.

## Versioned Files

```text
sva_flow/sva/
├── <design>.v0.sva
├── <design>.v0.1.sva
├── ...
├── <design>.v1.sva
└── <design>.v10.sva

sva_flow/bind/
├── <design>.v0.1.bind.sv
└── <design>.v1.bind.sv
```

## Iteration Data

File: `sva_flow/log/<design>.<version>.iter.json`

```json
{
  "design": "<design>",
  "base_version": "v0",
  "target_version": "v0.1",
  "promoted_to": null,
  "diversity_strategy": {
    "minor_index": 1,
    "requirement_focus": "counter/state bounds",
    "assertion_style": "single-cycle transition",
    "scope": "bind wrapper with internal state",
    "metric_target": "checker_proof",
    "report_response": "strengthen proof-core usage"
  },
  "analysis": {
    "top_module": "<top>",
    "clock": "<clk>",
    "reset": "<rst>",
    "requirement_pool_source": "sva_flow/log/<design>.v0.1.iter.json#/analysis",
    "analysis_mode": "initial_full|reused_pool|targeted_reanalysis",
    "requirements": []
  },
  "generation": {
    "report_feedback_sources": ["sva_flow/log/<design>.<base_version>.report.json"],
    "metric_targets": ["checker_coi", "checker_proof", "formal_coverage"],
    "assertions": [],
    "covers": []
  },
  "evaluation": {
    "local_static": {},
    "nice_syntax_screen": {
      "mode": "nice_syntax_screen_then_repair",
      "original_assertion_count": 10,
      "removed_assertions": [],
      "syntax_screen_complete": true,
      "syntax_error_assertion_count": 0,
      "surviving_assertion_count": 10,
      "syntax_rate": 1.0
    },
    "nice_fpv": {
      "status": "evaluated",
      "report_dir": "sva_flow_nice/<design>.<version>/reports",
      "assertions": {
        "proven": 8,
        "total": 10,
        "pass_rate": 0.8,
        "cex_or_error": 1,
        "undetermined_or_unprocessed": 1
      }
    }
  },
  "report_analysis": "sva_flow/log/<design>.<version>.report.json",
  "scoring": {
    "syntax_rate": 1.0,
    "syntax_screen_complete": true,
    "syntax_total_assertions": 10,
    "syntax_failed_assertions": 0,
    "syntax_surviving_assertions": 10,
    "fpv_assertion_pass_rate": 0.8,
    "fpv_assertions_proven": 8,
    "fpv_assertions_total": 10,
    "fpv_assertions_cex": 1,
    "fpv_assertions_undetermined": 1,
    "checker_coi_norm": 1.0,
    "checker_proof_norm": 0.8621,
    "formal_coverage_norm": 0.8621,
    "cover_reachability_diagnostic": 0.8,
    "cover_reachability": 0.8,
    "score": 0.9035,
    "promotable": true
  }
}
```

## Report Analysis Data

File: `sva_flow/log/<design>.<version>.report.json`

Produced by `.codex/agents/report_analysis.md` from JasperGold reports.

```json
{
  "design": "<design>",
  "version": "<version>",
  "report_dir": "sva_flow_nice/<design>.<version>/reports",
  "missing_reports": [],
  "metrics": {
    "fpv": {
      "assertions": {"total": 0, "proven": 0, "cex": 0, "undetermined": 0, "error": 0},
      "covers": {"total": 0, "covered": 0, "unreachable": 0, "undetermined": 0, "error": 0}
    },
    "formal_coverage": {"instances": []},
    "checker_coi": {"instances": []},
    "checker_proof": {"instances": []}
  },
  "gap_classification": ["proof_gap", "formal_gap"],
  "root_causes": [],
  "next_generation_targets": [],
  "skill_feedback": []
}
```

## History Data

File: `sva_flow/history/<design>.history.json`

```json
{
  "design": "<design>",
  "best_version": "v2",
  "best_score": 0.94,
  "best_metrics": {
    "assertions_proven": "12/12",
    "checker_coi": 98.5,
    "checker_proof": 91.2,
    "formal_coverage": 90.7,
    "cover_reachability": 0.88
  },
  "end_reason": null,
  "major_rounds": [
    {
      "major_version": "v0",
      "minors": [
        {"version": "v0.1", "fpv": "pass", "score": 0.88, "promoted": false},
        {"version": "v0.2", "fpv": "fail", "score": null, "promoted": false},
        {"version": "v0.3", "fpv": "pass", "score": 0.91, "promoted": true}
      ],
      "promoted_to": "v1",
      "skill_updated": true
    }
  ]
}
```

## End Criteria

- `v10` created: `end_reason="max_major_reached"`.
- JasperGold configuration unavailable: `end_reason="evaluation_unavailable"`.

## Agent Rules

- Orchestrator follows `.codex/agents/*.md` and `.codex/config.toml`.
- Orchestrator may run shell commands; evaluator behavior must match `.codex/agents/evaluator.md`.
- Requirements agent diagnoses RTL/spec obligations only; it does not generate SVA.
- Generator edits only SVA/bind/log generation fields; it does not run tools.
- Evaluator runs tools only; it does not edit generated SVA or skill files.
- Report analysis diagnoses JasperGold reports only; it does not edit SVA or skill files.
- Skill extractor updates `.codex/skills/sva-gen/SKILL.md` with reusable general guidance only.
- Always generate from current major version (`best_version`).
- Each minor is independent; do not build one minor candidate on another.
- Reuse the initial requirement pool for later rounds; use targeted re-analysis only under the requirements policy.

## User Command

When the user requests SVA generation or optimization:

1. Initialize: ensure `v0`, local static evaluation, NICE config, history, and a valid RTL/spec requirement pool.
2. Loop: run up to 10 major rounds x 3 independent minors; each minor selects pool/report-gap targets, generates SVA, evaluates, analyzes reports, and scores.
3. Select/promote: best promotable minor -> next major; update history and reusable `SKILL.md` guidance from round evidence.
4. Re-analyze only if allowed by the requirements policy.
5. Report: `best_version`, final FPV result, checker COI, checker proof, formal coverage, and cover reachability.
