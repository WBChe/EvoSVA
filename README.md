<div align="center">

<h1> EvoSVA: Evolutionary SVA Generation via Skill Learning from Verification Trajectories </h1>

<h5 align="center"> If you find this project useful, please give us a star🌟. </h5>


<h5 align="center"> 

<a href='https://arxiv.org/abs/2612.10971'><img src='https://img.shields.io/badge/Paper-Arxiv-red'></a>
<a href='https://github.com/WBChe/EvoSVA/tree/main/benchmarks'><img src='https://img.shields.io/badge/Dataset-Github-blue'></a>
<a href='https://github.com/WBChe/EvoSVA/blob/main/.codex/skills/sva-gen/SKILL.md'><img src='https://img.shields.io/badge/Skill-SKILL.md-8B5CF6'></a>


</h5>
</div>

## Description

`EvoSVA` is a tool-grounded, versioned, and skill-evolving framework for generating SystemVerilog Assertions (SVA) from RTL and design requirements. It turns assertion generation into an iterative formal-verification loop: analyze design obligations, generate diverse SVA candidates, evaluate them with local static checks and JasperGold FPV, promote the best valid candidate, and distill report-backed lessons into reusable SVA-generation skills.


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

Stop when `v10` exists, no promotable candidate is found, or NICE/JasperGold evaluation is unavailable.

See `AGENTS.md` for the authoritative orchestration contract.

## 🛠️ Dependencies

Required locally:

- Python 3
- Codex project configuration in `.codex/`

Required for full FPV:

- Cadence JasperGold on the remote EDA host (NICE SSH access)
- license environment supporting `module load lic jasper`
- private `sva_flow/config/nice.json`

## 🚀 Running

### SVA generation experiment

Run from the repository root with `codex` on `PATH` and NICE configured as described in [JasperGold FPV](#-jaspergold-fpv).

```bash
python3 run_experiment.py versatile_counter
```

Replace `versatile_counter` with a design from `sva_flow/design_all.json`. Each invocation starts a fresh Codex session and asks it to follow `AGENTS.md` through `v10`. Add `--dry-run` to preview the prompt. Run logs are saved under `sva_flow/output/experiments/`.

### Mutation evaluation

Run from the repository root after generating the promoted SVA, bind files, and history for the cases in `benchmarks_mutant/`. The script uses the OpenSSH host alias `nice` to run JasperGold.

```bash
python3 run_mutants.py
```

Per-mutant results and the summary are written to `benchmarks_mutant/nice_results/mutants.csv` and `benchmarks_mutant/nice_results/summary.csv`. Detection results require matching original-design reports archived under `benchmarks_mutant/nice_results/<case>/original/`.

### Running one round manually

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

## 🔍 JasperGold FPV

Create a private NICE (our remote server) config from the example:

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

## 📦 Outputs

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

## 🌱 Skill Evolution

EvoSVA treats skill updates as round-level changes. After all three candidates in a major round are evaluated, the skill extractor compares the promoted candidate against failed and non-promoted candidates, then updates `.codex/skills/sva-gen/SKILL.md` with reusable guidance only.

Skill updates should capture:

- property patterns that improved correctness, COI, proof, coverage, or non-vacuity
- anti-patterns that caused `cex`, `ar_cex`, errors, undetermined proofs, unreachable covers, low COI, or over-broad assumptions
- report-backed guardrails that can transfer to future designs

They should not store case-by-case notes for one design.

## 🔗 Citation
If you find this repository is useful, please star🌟 this repo and cite🖇️ our paper.
```bibtex
@article{che2026evosva,
  title={EvoSVA: Evolutionary SVA Generation via Skill Learning from Verification Trajectories},
  author={Che, Wenbin and Zhang, Hongce},
  journal={arXiv preprint arXiv:2612.10971},
  year={2026}
}
```

## 🙏 Acknowledgment
Our work is primarily based on the following work. We are sincerely grateful for their work.
- [AssertLLM](https://github.com/hkust-zhiyao/AssertLLM) — Design specifications and reference RTL for assertion generation.
- [AssertLLM2](https://github.com/hkust-zhiyao/AssertLLM2) — Structured specifications, reference RTL, and mutated designs for evaluating generated assertions.
