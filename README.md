# EvoSVA

`EvoSVA` is a tool-grounded, versioned, and skill-evolving framework for generating SystemVerilog Assertions (SVA) from RTL and design requirements. It turns assertion generation into an iterative formal-verification loop: analyze design obligations, generate diverse SVA candidates, evaluate them with local static checks and JasperGold FPV, promote the best valid candidate, and distill report-backed lessons into reusable SVA-generation skills.

## Directory Layout

```text
EvoSVA/
├── AGENTS.md                    # Orchestrator rules, scoring, and end criteria
├── README_drrtl.md              # Reference style: DR_RTL project README
├── README_rtlevolve.md          # Reference style: Verilog-Evolve project README
├── experiment.md                # Recorded EvoSVA v0-v10 result trajectories
├── experiment_plan.md           # Paper experiment plan and benchmark suite
├── benchmarks/                  # RTL designs and spec.md files
├── .codex/
│   ├── config.toml              # Codex project-agent configuration
│   ├── agents/                  # Requirements, generator, evaluator, report analysis, skill extractor
│   └── skills/sva-gen/          # Evolving SVA generation skill pack
└── sva_flow/
    ├── design_all.json          # Design registry: top, clock, reset, RTL files, spec path
    ├── rtl/                     # Optional local RTL staging area
    ├── spec/                    # Optional local spec staging area
    ├── sva/                     # Generated assertions: <design>.<version>.sva
    ├── bind/                    # Bind wrappers: <design>.<version>.bind.sv
    ├── log/                     # iter.json, report.json, skill evidence/update artifacts
    ├── history/                 # Per-design major-round histories
    ├── schema/                  # JSON schemas for logs and histories
    ├── templates/               # JasperGold Tcl templates
    ├── config/                  # NICE config; do not commit credentials
    └── scripts/                 # Evaluation, NICE, scoring, promotion, report parsing
```

## Workflow

EvoSVA uses a fixed major/minor evolutionary loop:

```text
v0 -> evaluate v0.1, v0.2, v0.3 -> promote best to v1
v1 -> evaluate v1.1, v1.2, v1.3 -> promote best to v2
...
v9 -> evaluate v9.1, v9.2, v9.3 -> promote best to v10
```

For each major round:

1. Reuse the initial RTL/spec requirement pool unless RTL, spec, or report evidence requires targeted re-analysis.
2. Generate exactly three independent minor candidates with different requirement focus, assertion style, scope, and metric target.
3. Run local static evaluation and NICE-hosted JasperGold FPV for every minor.
4. Parse `fpv`, `formal_coverage`, `checker_coi`, and `checker_proof` reports.
5. Score candidates and promote the highest-scoring promotable minor to the next major version.
6. Update `.codex/skills/sva-gen/SKILL.md` from all three candidates in the round, including failed and non-promoted anti-patterns.

Stop when `v10` exists, no promotable candidate is found, target thresholds are met for two consecutive major versions, or NICE/JasperGold evaluation is unavailable.

See `AGENTS.md` for the authoritative orchestration contract.

## Agents

| Agent | Role |
| --- | --- |
| `.codex/agents/requirements.md` | Extract reusable design facts and atomic RTL/spec obligations. |
| `.codex/agents/generator.md` | Generate SVA and bind files from the current major version, requirement pool, report gaps, and skill guidance. |
| `.codex/agents/evaluator.md` | Run evaluation tools only; it does not edit generated SVA or skills. |
| `.codex/agents/report_analysis.md` | Diagnose JasperGold reports and write structured report feedback. |
| `.codex/agents/skill_extractor.md` | Distill reusable SVA patterns and anti-patterns into the skill pack after a full major round. |

## Scoring

Higher is better.

```text
score = 0.20 * static_quality
      + 0.25 * fpv_correctness
      + 0.20 * checker_coi_norm
      + 0.20 * checker_proof_norm
      + 0.10 * formal_coverage_norm
      + 0.05 * cover_reachability
      - penalty
```

Promotion requires local static pass, available NICE reports, all generated assertions proven, no `cex` / `ar_cex` / `error`, and either score improvement or an approved report-gap closure.

Default target thresholds:

- assertions proven: `100%`
- checker COI: `>= 95%`
- checker proof: `>= 90%`
- formal coverage: `>= 90%`
- cover reachability: `>= 85%`

## Running

Prepare a major round for Codex SVA generation:

```bash
cd sva_flow
python3 scripts/iterate_sva.py <design> --base-major 0 --prepare-only
```

Codex then generates:

```text
sva_flow/sva/<design>.v0.1.sva
sva_flow/sva/<design>.v0.2.sva
sva_flow/sva/<design>.v0.3.sva
sva_flow/bind/<design>.v0.1.bind.sv
sva_flow/bind/<design>.v0.2.bind.sv
sva_flow/bind/<design>.v0.3.bind.sv
```

Evaluate the three candidates, parse reports, score them, and promote the winner:

```bash
cd sva_flow
python3 scripts/iterate_sva.py <design> --base-major 0 --config config/nice.json --remote-timeout 1800
```

Repeat with `--base-major 1`, `--base-major 2`, and so on until `v10` exists.

If JasperGold has already run and reports only need to be collected and scored:

```bash
cd sva_flow
python3 scripts/iterate_sva.py <design> --base-major 0 --config config/nice.json --collect-only
```

## Local Static Evaluation

Run local checks for a generated candidate:

```bash
cd sva_flow
python3 scripts/evaluate.py <design> <version>
```

Example:

```bash
python3 scripts/evaluate.py i2c v0.1
```

The local evaluator checks syntax heuristics, bindability, signal validity, requirement coverage, non-vacuity hints, and style before spending remote FPV time.

## NICE JasperGold FPV

Create a private NICE config from the example:

```bash
cd sva_flow
cp config/nice.example.json config/nice.json
# edit config/nice.json; keep passwords out of git
```

Run the remote FPV pipeline:

```bash
python3 scripts/run_nice.py <design> <version> --config config/nice.json
```

The pipeline stages RTL, SVA, bind files, filelists, and `fpv.tcl`, uploads them to NICE, runs:

```bash
module load lic jasper && jg -no_gui fpv.tcl
```

and downloads reports into:

```text
sva_flow_nice/<design>.<version>/reports/
```

Expected reports:

```text
<design>.<version>.fpv.rpt
<design>.<version>.formal_coverage.rpt
<design>.<version>.checker_coi.rpt
<design>.<version>.checker_proof.rpt
```

Use `--dry-run` to create the local NICE stage without connecting:

```bash
python3 scripts/run_nice.py <design> <version> --config config/nice.example.json --dry-run
```

## Outputs

Per candidate:

```text
sva_flow/sva/<design>.<version>.sva
sva_flow/bind/<design>.<version>.bind.sv
sva_flow/log/<design>.<version>.iter.json
sva_flow/log/<design>.<version>.report.json
sva_flow_nice/<design>.<version>/reports/
```

Per major round:

```text
sva_flow/log/<design>.vX.skill_evidence.json
sva_flow/log/<design>.vX.skill_update.json
```

Per design:

```text
sva_flow/history/<design>.history.json
```

`history.json` records every minor attempt, score, FPV status, promoted candidate, best metrics, and end reason.

## Benchmark Suite

`sva_flow/design_all.json` registers the currently configured designs and their RTL/spec paths. The broader paper plan in `experiment_plan.md` targets 20 benchmark designs across arithmetic, communication, crypto, DSP, memory, SoC, and video-controller categories.

Current registry examples include:

```text
sha3
ecg
i2c
pairing
gaussian_noise_generator
fpga-based_median_filter
versatile_counter
viterbi_tx_rx
apb_to_i2c
quad_spi_flash_controller
```

## Skill Evolution

EvoSVA treats skill updates as round-level changes. After all three candidates in a major round are evaluated, the skill extractor compares the promoted candidate against failed and non-promoted candidates, then updates `.codex/skills/sva-gen/SKILL.md` with reusable guidance only.

Skill updates should capture:

- property patterns that improved correctness, COI, proof, coverage, or non-vacuity
- anti-patterns that caused `cex`, `ar_cex`, errors, undetermined proofs, unreachable covers, low COI, or over-broad assumptions
- report-backed guardrails that can transfer to future designs

They should not store case-by-case notes for one design.

## Dependencies

Required locally:

- Python 3
- Codex project configuration in `.codex/`
- Access to the repository RTL/spec files

Required for full FPV:

- NICE SSH access
- Cadence JasperGold on the remote EDA host
- license environment supporting `module load lic jasper`
- private `sva_flow/config/nice.json`
