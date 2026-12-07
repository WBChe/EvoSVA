#!/usr/bin/env python3
"""Launch a fresh Codex session for one EvoSVA benchmark."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
FLOW = ROOT / "sva_flow"


def experiment_prompt(design):
    return f"""Use EvoSVA to generate and optimize SystemVerilog Assertions for the
registered design `{design}` in `sva_flow/design_all.json`.

Read and follow the repository's `AGENTS.md`, `.codex/agents/` instructions,
and `.codex/skills/sva-gen/SKILL.md`. Execute the experiment and write the
repository artifacts. Initialize or verify the v0 seed, RTL/spec inputs,
requirement pool, history, and NICE configuration as described in AGENTS.md.

Run through v10, for up to 10 major rounds with three independent minor
candidates per round.
"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("design", help="case name from sva_flow/design_all.json")
    parser.add_argument("--model", help="override the configured Codex model")
    parser.add_argument("--dry-run", action="store_true", help="print the prompt without launching Codex")
    args = parser.parse_args()

    designs = json.loads((FLOW / "design_all.json").read_text(encoding="utf-8"))
    if args.design not in designs:
        parser.error(f"unknown design {args.design!r}. See sva_flow/design_all.json.")

    prompt = experiment_prompt(args.design)
    if args.dry_run:
        print(prompt, end="")
        return 0

    codex = shutil.which("codex")
    if not codex:
        parser.error("codex is required on PATH")

    output_root = FLOW / "output" / "experiments"
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix=f"{args.design}-", dir=output_root))
    (run_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    command = [
        codex, "exec", "--cd", str(ROOT), "--sandbox", "workspace-write",
        "--json", "--output-last-message", str(run_dir / "final.txt"),
    ]
    if args.model:
        command.extend(["--model", args.model])

    print(f"Codex run logs are in {run_dir}", flush=True)
    with (run_dir / "events.jsonl").open("w", encoding="utf-8") as events:
        completed = subprocess.run(
            [*command, "-"], cwd=ROOT, input=prompt, text=True,
            encoding="utf-8", stdout=events,
        )
    if completed.returncode:
        return completed.returncode

    history_path = FLOW / "history" / f"{args.design}.history.json"
    if history_path.is_file():
        history = json.loads(history_path.read_text(encoding="utf-8"))
        summary_keys = ("best_version", "best_metrics", "end_reason")
        print(json.dumps({key: history.get(key) for key in summary_keys}, indent=2))
        if (
            history.get("best_version") == "v10"
            and history.get("end_reason") == "max_major_reached"
            and (FLOW / "sva" / f"{args.design}.v10.sva").is_file()
        ):
            return 0

    print(f"The v10 target was not verified. See {run_dir / 'final.txt'}.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
