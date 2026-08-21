#!/usr/bin/env python3
"""Orchestrate EvoSVA major/minor SVA evaluation rounds.

This script implements the major/minor selection loop for EvoSVA:
- one major round has exactly N minor attempts, default 3;
- Codex/agents generate candidate SVA files for vX.1..vX.N;
- this script evaluates all candidates concurrently, then parses JasperGold reports,
  scores them, promotes the best passing candidate to v(X+1), and updates history.

The script intentionally does not synthesize SVA text by itself. Generation remains an
agent/skill step so that SKILL.md can evolve between major rounds.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from assertion_analysis import aggregate_patterns, analyze_assertions, extract_generation_metadata
from fpv_results import analyze_property_results, parse_property_results, summarize_property_results


ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DEFAULT_ATTEMPTS = 3
DEFAULT_STOP_MAJOR = 10
DEFAULT_REGRESSION_TOLERANCE = 0.005
SCORE_WEIGHTS = {
    "syntax_rate": 0.10,
    "checker_coi_norm": 0.20,
    "checker_proof_norm": 0.35,
    "formal_coverage_norm": 0.35,
}
PROVEN_RESULTS = {"proven", "marked_proven"}
BAD_RESULTS = {"cex", "ar_cex", "undetermined", "unknown", "unprocessed", "error"}

STRATEGIES = [
    {
        "requirement_focus": "complete next-state relation",
        "assertion_style": "global transition equations",
        "scope": "bind wrapper with internal state",
        "metric_target": "checker_proof",
        "report_response": "strengthen proof-core usage",
    },
    {
        "requirement_focus": "boundary condition",
        "assertion_style": "single-cycle transition",
        "scope": "bind wrapper with internal state",
        "metric_target": "formal_coverage",
        "report_response": "add boundary covers",
    },
    {
        "requirement_focus": "shared resource state",
        "assertion_style": "owner-local branch table",
        "scope": "module-local checker",
        "metric_target": "checker_coi",
        "report_response": "increase structural observation",
    },
]


def load_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def design_cfg(design):
    all_designs = load_json(ROOT / "design_all.json", {})
    if design not in all_designs:
        raise SystemExit(f"unknown design: {design}")
    return all_designs[design]


def version(base_major, minor=None):
    base = f"v{base_major}"
    return f"{base}.{minor}" if minor is not None else base


def minor_versions(base_major, attempts):
    return [version(base_major, i) for i in range(1, attempts + 1)]


def iter_path(design, ver):
    return ROOT / "log" / f"{design}.{ver}.iter.json"


def report_path(design, ver):
    return ROOT / "log" / f"{design}.{ver}.report.json"


def skill_evidence_path(design, base_ver):
    return ROOT / "log" / f"{design}.{base_ver}.skill_evidence.json"


def skill_update_path(design, base_ver):
    return ROOT / "log" / f"{design}.{base_ver}.skill_update.json"


def skill_path():
    return REPO / ".codex" / "skills" / "sva-gen" / "SKILL.md"


def file_sha256(path):
    path = Path(path)
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sva_path(design, ver):
    return ROOT / "sva" / f"{design}.{ver}.sva"


def bind_path(design, ver):
    return ROOT / "bind" / f"{design}.{ver}.bind.sv"


def history_path(design):
    return ROOT / "history" / f"{design}.history.json"


def extracted_generation(design, ver, strategy=None):
    data = load_json(iter_path(design, ver), {}) or {}
    generation = data.get("generation", {}) or {}
    if generation.get("metadata_complete"):
        return generation
    path = sva_path(design, ver)
    if not path.exists():
        return generation
    extracted = extract_generation_metadata(
        path.read_text(encoding="utf-8"),
        strategy or data.get("diversity_strategy", {}),
    )
    return {
        **generation,
        "assertions": extracted["assertions"],
        "covers": extracted["covers"],
        "metadata_source": "automatic_sva_extraction",
        "metadata_complete": bool(extracted["assertions"]),
    }


def assertion_names(generation):
    return {
        item.get("name")
        for item in generation.get("assertions", [])
        if item.get("name")
    }


def sv_semantic_fingerprint(path):
    path = Path(path)
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//.*", "", text)
    text = re.sub(r"\s+", "", text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def candidate_semantically_matches_base(design, base_ver, ver):
    return (
        sv_semantic_fingerprint(sva_path(design, base_ver))
        == sv_semantic_fingerprint(sva_path(design, ver))
        and sv_semantic_fingerprint(bind_path(design, base_ver))
        == sv_semantic_fingerprint(bind_path(design, ver))
    )


def base_convergence_reference(design, base_ver):
    report = load_json(report_path(design, base_ver), {}) or {}
    data = load_json(iter_path(design, base_ver), {}) or {}
    if not report:
        return None
    scoring = data.get("scoring", {}) or {}
    metrics = report.get("metrics", {})
    fpv = metrics.get("fpv", {})
    assertions = fpv.get("assertions", {})
    proven_all = (
        int(assertions.get("total", 0)) > 0
        and int(assertions.get("proven", 0)) == int(assertions.get("total", 0))
        and not int(assertions.get("cex", 0))
        and not int(assertions.get("ar_cex", 0))
        and not int(assertions.get("undetermined", 0))
        and not int(assertions.get("error", 0))
        and not int(assertions.get("unprocessed", 0))
    )
    generation = extracted_generation(design, base_ver)
    generated_assertions = assertion_names(generation)
    property_trajectory = report.get("property_trajectory", {})
    property_results = (
        property_trajectory
        if isinstance(property_trajectory, list)
        else property_trajectory.get("properties", [])
    )
    required_core = set()
    excluded_assertions = {}
    for prop in property_results:
        if prop.get("kind") != "assertion":
            continue
        leaf = prop.get("leaf_name")
        if not leaf or leaf not in generated_assertions:
            continue
        result = prop.get("result")
        if result in PROVEN_RESULTS:
            required_core.add(leaf)
        elif result in BAD_RESULTS:
            excluded_assertions[leaf] = result
        else:
            excluded_assertions[leaf] = result or "unknown"
    fpv_pass_rate = (
        int(assertions.get("proven", 0)) / int(assertions.get("total", 0))
        if int(assertions.get("total", 0)) else 0.0
    )
    covers = fpv.get("covers", {})
    cover_reachability = (
        int(covers.get("covered", 0)) / int(covers.get("total", 0))
        if int(covers.get("total", 0)) else 0.0
    )
    checker_coi_norm = top_percent(metrics.get("checker_coi", {})) / 100
    checker_proof_norm = top_percent(metrics.get("checker_proof", {})) / 100
    formal_coverage_norm = top_percent(metrics.get("formal_coverage", {})) / 100
    report_score = (
        SCORE_WEIGHTS["syntax_rate"] * float(scoring.get("syntax_rate", scoring.get("syntax_pass", 1.0)))
        + SCORE_WEIGHTS["checker_coi_norm"] * checker_coi_norm
        + SCORE_WEIGHTS["checker_proof_norm"] * checker_proof_norm
        + SCORE_WEIGHTS["formal_coverage_norm"] * formal_coverage_norm
    )
    return {
        "version": base_ver,
        "core_assertions": required_core,
        "excluded_assertions": excluded_assertions,
        "all_base_assertions_proven": proven_all,
        "score": round(report_score, 4),
        "checker_coi_norm": round(checker_coi_norm, 4),
        "checker_proof_norm": round(checker_proof_norm, 4),
        "formal_coverage_norm": round(formal_coverage_norm, 4),
        "cover_reachability": round(cover_reachability, 4),
    }


def default_analysis(design, cfg, previous_report):
    reset = cfg.get("reset")
    return {
        "top_module": cfg.get("top", design),
        "clock": cfg.get("clock"),
        "reset": reset,
        "reset_active": cfg.get("reset_active", "high"),
        "disable_condition": cfg.get("reset_expression") or (f"!{reset}" if cfg.get("reset_active") == "low" else reset),
        "requirements": [
            {
                "id": "RPT-NEXT",
                "text": "Use prior JasperGold reports to target remaining correctness, proof, COI, and formal coverage gaps.",
                "class": "report_feedback",
                "kind": "assertion_or_cover",
                "metric_targets": ["checker_coi", "checker_proof", "formal_coverage"],
                "source": previous_report or "spec",
            }
        ],
        "open_questions": [],
    }


def prepare_round(design, base_major, attempts):
    if base_major > 0:
        previous_base = version(base_major - 1)
        update_file = skill_update_path(design, previous_base)
        update = load_json(update_file, {}) or {}
        evidence_file = skill_evidence_path(design, previous_base)
        if not update and evidence_file.exists():
            write_pending_skill_update(
                design,
                base_major - 1,
                str(evidence_file.relative_to(REPO)),
            )
            update = load_json(update_file, {}) or {}
        if update.get("status") != "completed":
            raise SystemExit(
                f"skill update for {previous_base} is not completed; update "
                f".codex/skills/sva-gen/SKILL.md from "
                f"sva_flow/log/{design}.{previous_base}.skill_evidence.json, then run: "
                f"python3 scripts/iterate_sva.py {design} --base-major {base_major - 1} "
                f"--ack-skill-update"
            )
    cfg = design_cfg(design)
    base_ver = version(base_major)
    previous_report = f"sva_flow/log/{design}.{base_ver}.report.json" if report_path(design, base_ver).exists() else None
    if previous_report is None:
        base_iter = load_json(iter_path(design, base_ver), {}) or {}
        previous_report = base_iter.get("report_analysis")
    base_ref = base_convergence_reference(design, base_ver)
    preservation_policy = {
        "mode": "preserve_valid_core_then_extend",
        "base_version": base_ver,
        "base_report": previous_report,
        "required_assertion_retention_rate": 1.0 if base_ref and base_ref["core_assertions"] else 0.0,
        "regression_tolerance": DEFAULT_REGRESSION_TOLERANCE,
        "core_assertions": sorted(base_ref["core_assertions"]) if base_ref else [],
        "excluded_assertions": base_ref["excluded_assertions"] if base_ref else {},
        "rules": [
            "Start every minor candidate from the current major version's valid assertion core.",
            "Do not retain failed, undetermined, errored, or report-harmful assertions as mandatory inherited core.",
            "Do not delete or rename inherited valid assertion labels unless report evidence shows they are failing, vacuous, or harmful.",
            "Add new requirement-backed assertions and covers as an incremental delta.",
            "Convergence diagnostics record score, checker COI, checker proof, and formal coverage regressions; cover reachability is diagnostic-only.",
        ],
    }
    prepared = []
    for idx, ver in enumerate(minor_versions(base_major, attempts), start=1):
        strategy = dict(STRATEGIES[(idx - 1) % len(STRATEGIES)])
        strategy["minor_index"] = idx
        data = load_json(iter_path(design, ver), {}) or {}
        data.update({
            "design": design,
            "base_version": base_ver,
            "target_version": ver,
            "promoted_to": None,
            "diversity_strategy": strategy,
            "analysis": data.get("analysis") or default_analysis(design, cfg, previous_report),
            "generation": data.get("generation") or {
                "report_feedback_sources": [previous_report] if previous_report else [],
                "metric_targets": [strategy["metric_target"]],
                "preservation_policy": preservation_policy,
                "assertions": [],
                "covers": [],
            },
            "evaluation": data.get("evaluation") or {},
            "report_analysis": data.get("report_analysis"),
            "scoring": data.get("scoring") or {},
        })
        write_json(iter_path(design, ver), data)
        prepared.append(str(iter_path(design, ver).relative_to(REPO)))
    return prepared


def ensure_candidate_files(design, ver, base_ver):
    missing = []
    if not sva_path(design, ver).exists():
        missing.append(str(sva_path(design, ver).relative_to(REPO)))
    if not bind_path(design, ver).exists():
        base_bind = bind_path(design, base_ver)
        if base_bind.exists():
            bind_path(design, ver).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(base_bind, bind_path(design, ver))
        else:
            missing.append(str(bind_path(design, ver).relative_to(REPO)))
    if missing:
        raise FileNotFoundError(f"candidate {ver} is missing generated files: {', '.join(missing)}")


def enforce_candidate_diversity(design, base_ver, versions):
    """Reject cloned candidate SVA files before spending NICE/JasperGold time."""
    base_hash = file_sha256(sva_path(design, base_ver))
    candidate_hashes = {}
    cloned_from_base = []
    duplicate_groups = {}

    for ver in versions:
        digest = file_sha256(sva_path(design, ver))
        candidate_hashes[ver] = digest
        if digest and base_hash and digest == base_hash:
            cloned_from_base.append(ver)
        duplicate_groups.setdefault(digest, []).append(ver)

    duplicate_sets = [
        group for digest, group in duplicate_groups.items()
        if digest and len(group) > 1
    ]
    if cloned_from_base or duplicate_sets:
        details = []
        if cloned_from_base:
            details.append(
                "candidates identical to base {}: {}".format(
                    base_ver, ", ".join(cloned_from_base)
                )
            )
        if duplicate_sets:
            details.append(
                "duplicate minor candidate groups: {}".format(
                    "; ".join(", ".join(group) for group in duplicate_sets)
                )
            )
        raise SystemExit(
            "candidate diversity check failed; regenerate the round with "
            "normal generator agents before evaluation (" + " | ".join(details) + ")"
        )


def run_cmd(args, cwd=ROOT, check=False):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if check and result.returncode != 0:
        raise RuntimeError("command failed: {}\nSTDOUT:\n{}\nSTDERR:\n{}".format(" ".join(args), result.stdout, result.stderr))
    return result


def run_local_static(design, ver):
    result = run_cmd([sys.executable, str(ROOT / "scripts" / "evaluate.py"), design, ver], cwd=ROOT)
    return result


def enrich_generation_metadata(design, ver):
    data = load_json(iter_path(design, ver), {}) or {}
    generation = data.get("generation", {}) or {}
    extracted = extract_generation_metadata(
        sva_path(design, ver).read_text(encoding="utf-8"),
        data.get("diversity_strategy", {}),
    )
    generation["assertions"] = extracted["assertions"]
    generation["covers"] = extracted["covers"]
    generation["metadata_source"] = "automatic_sva_extraction"
    generation["metadata_complete"] = bool(extracted["assertions"])
    generation["pattern_classes"] = sorted({
        item["pattern_class"] for item in extracted["assertions"]
    })
    generation["cover_pattern_classes"] = sorted({
        item["pattern_class"] for item in extracted["covers"]
    })
    data["generation"] = generation
    write_json(iter_path(design, ver), data)
    return generation


def run_nice(design, ver, config, remote_timeout, collect_only=False, skip_static=False):
    cmd = [sys.executable, str(ROOT / "scripts" / "run_nice.py"), design, ver, "--config", config]
    if remote_timeout:
        cmd.extend(["--remote-timeout", str(remote_timeout)])
    if collect_only:
        cmd.append("--collect-only")
    if skip_static:
        cmd.append("--skip-static")
    return run_cmd(cmd, cwd=ROOT)


def nice_run_summary(design, ver):
    return load_json(ROOT / "output" / f"{design}.{ver}" / "nice_run.json", {}) or {}


def nice_early_errors(design, ver):
    summary = nice_run_summary(design, ver)
    lines = summary.get("early_error_excerpt") or []
    early_log = summary.get("early_error_log")
    if early_log:
        log_path = Path(early_log)
        if log_path.exists():
            lines.extend(log_path.read_text(encoding="utf-8", errors="replace").splitlines())
    local_report_dir = summary.get("report_dir") or summary.get("local_report_dir")
    if local_report_dir:
        for rel in ("logs/jasper_early_error.log", "logs/jasper_stdout.log", "logs/jasper_stderr.log"):
            log_path = Path(local_report_dir) / rel
            if log_path.exists():
                for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if re.search(r"\[ERROR \((VERI|ENL)-|ERROR \(ENL[0-9]+\)|problem encountered at line", line):
                        lines.append(line)
    errors = []
    seen = set()
    for line in lines:
        match = re.search(r"(?P<file>[^\s:]+\.sva)\((?P<line>\d+)\):\s*(?P<message>.*)", line)
        if not match:
            continue
        key = (match.group("file"), int(match.group("line")), match.group("message"))
        if key in seen:
            continue
        seen.add(key)
        code_match = re.search(r"\[ERROR \((?P<code>[^)]+)\)\]", line)
        errors.append({
            "file": match.group("file"),
            "line": int(match.group("line")),
            "message": match.group("message").strip(),
            "code": code_match.group("code") if code_match else None,
            "raw": line,
        })
    return errors


def line_offsets(text):
    starts = [0]
    for match in re.finditer("\n", text):
        starts.append(match.end())
    return starts


def offset_to_line(starts, offset):
    lo, hi = 0, len(starts) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if starts[mid] <= offset:
            lo = mid + 1
        else:
            hi = mid - 1
    return hi + 1


def find_sva_assertion_blocks(sva_text):
    starts = line_offsets(sva_text)
    blocks = {}
    for match in re.finditer(
        r"\bproperty\s+(?P<property>[A-Za-z_][A-Za-z0-9_$]*)\s*;(?P<body>.*?)\bendproperty\b",
        sva_text,
        re.S,
    ):
        prop = match.group("property")
        blocks.setdefault(prop, {"property": prop})["property_span"] = match.span()
        blocks[prop]["start_line"] = offset_to_line(starts, match.start())
        blocks[prop]["end_line"] = offset_to_line(starts, match.end())
    for match in re.finditer(
        r"(?P<label>[A-Za-z_][A-Za-z0-9_$]*)\s*:\s*assert\s+property\s*\(\s*(?P<property>[A-Za-z_][A-Za-z0-9_$]*)\s*\)\s*;",
        sva_text,
        re.S,
    ):
        prop = match.group("property")
        row = blocks.setdefault(prop, {"property": prop})
        row["assertion"] = match.group("label")
        row["assert_span"] = match.span()
        row.setdefault("start_line", offset_to_line(starts, match.start()))
        row["end_line"] = max(row.get("end_line", 0), offset_to_line(starts, match.end()))
    for match in re.finditer(
        r"(?P<label>[A-Za-z_][A-Za-z0-9_$]*)\s*:\s*assert\s+property\s*\((?P<expr>.*?)\)\s*;",
        sva_text,
        re.S,
    ):
        label = match.group("label")
        expr = match.group("expr").strip()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", expr):
            continue
        blocks.setdefault(label, {"property": None, "assertion": label})["inline_assert_span"] = match.span()
        blocks[label]["start_line"] = offset_to_line(starts, match.start())
        blocks[label]["end_line"] = offset_to_line(starts, match.end())
    return blocks


def map_syntax_errors_to_assertions(sva_text, errors):
    blocks = find_sva_assertion_blocks(sva_text)
    mapped = []
    for error in errors:
        line = int(error.get("line", 0))
        candidates = []
        for block in blocks.values():
            if block.get("start_line", 0) <= line <= block.get("end_line", 0):
                candidates.append(block)
        for block in candidates:
            assertion = block.get("assertion")
            if assertion:
                mapped.append({
                    "assertion": assertion,
                    "property": block.get("property"),
                    "line": line,
                    "error": error,
                })
    dedup = {}
    for item in mapped:
        dedup.setdefault(item["assertion"], item)
    return list(dedup.values())


def remove_assertions_from_sva(sva_text, removals):
    blocks = find_sva_assertion_blocks(sva_text)
    spans = []
    for removal in removals:
        assertion = removal.get("assertion")
        prop = removal.get("property")
        for block in blocks.values():
            if assertion and block.get("assertion") != assertion:
                continue
            if prop and block.get("property") != prop:
                continue
            for key in ("property_span", "assert_span", "inline_assert_span"):
                if key in block:
                    spans.append(block[key])
    if not spans:
        return sva_text, 0
    spans = sorted(set(spans), reverse=True)
    edited = sva_text
    removed = 0
    for start, end in spans:
        left = start
        while left > 0 and edited[left - 1] in " \t":
            left -= 1
        if left > 0 and edited[left - 1] == "\n":
            left -= 1
        right = end
        while right < len(edited) and edited[right] in " \t":
            right += 1
        if right < len(edited) and edited[right] == "\n":
            right += 1
        edited = edited[:left] + edited[right:]
        removed += 1
    return edited, removed


def filter_generation_after_removal(design, ver, removed_assertions):
    if not removed_assertions:
        return
    removed = set(removed_assertions)
    data = load_json(iter_path(design, ver), {}) or {}
    generation = data.get("generation", {}) or {}
    generation["syntax_removed_assertions"] = sorted(removed)
    generation["assertions"] = [
        item for item in generation.get("assertions", [])
        if item.get("name") not in removed
    ]
    data["generation"] = generation
    write_json(iter_path(design, ver), data)


def run_syntax_screen_and_repair(design, ver, config, remote_timeout, collect_only=False):
    original_text = sva_path(design, ver).read_text(encoding="utf-8")
    original_generation = enrich_generation_metadata(design, ver)
    original_assertions = [item.get("name") for item in original_generation.get("assertions", []) if item.get("name")]
    syntax = {
        "mode": "nice_syntax_screen_then_repair",
        "original_assertion_count": len(original_assertions),
        "removed_assertions": [],
        "unmapped_errors": [],
        "attempts": [],
    }
    backup = ROOT / "output" / f"{design}.{ver}" / "pre_syntax_repair.sva"
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        backup.write_text(original_text, encoding="utf-8")

    max_passes = max(1, len(original_assertions) + 2)
    static_result = None
    nice_result = None
    for pass_index in range(1, max_passes + 1):
        static_result = run_local_static(design, ver)
        nice_result = run_nice(design, ver, config, remote_timeout, collect_only=collect_only, skip_static=True)
        errors = nice_early_errors(design, ver)
        attempt = {
            "pass": pass_index,
            "local_static_returncode": static_result.returncode,
            "nice_returncode": nice_result.returncode,
            "nice_status": nice_run_summary(design, ver).get("status"),
            "errors": errors,
        }
        syntax["attempts"].append(attempt)
        if not errors:
            break
        if collect_only:
            syntax["unmapped_errors"].extend(errors)
            break
        sva_text = sva_path(design, ver).read_text(encoding="utf-8")
        removals = map_syntax_errors_to_assertions(sva_text, errors)
        attempt["mapped_assertions"] = removals
        if not removals:
            syntax["unmapped_errors"].extend(errors)
            break
        edited, removed_span_count = remove_assertions_from_sva(sva_text, removals)
        if edited == sva_text or removed_span_count == 0:
            syntax["unmapped_errors"].extend(errors)
            break
        sva_path(design, ver).write_text(edited, encoding="utf-8")
        removed_names = [item["assertion"] for item in removals if item.get("assertion")]
        syntax["removed_assertions"].extend(name for name in removed_names if name not in syntax["removed_assertions"])
        filter_generation_after_removal(design, ver, removed_names)
        enrich_generation_metadata(design, ver)
    removed = set(syntax["removed_assertions"])
    unmapped = bool(syntax["unmapped_errors"])
    if unmapped:
        # If Jasper reports a syntax/elaboration/bind error that cannot be mapped
        # to an assertion block, the assertion-level screen is not trustworthy.
        # Count the remaining candidate as failed instead of reporting a false 1.0.
        survived = 0
        failed = len(original_assertions)
    else:
        survived = max(0, len(original_assertions) - len(removed))
        failed = len(removed)
    syntax["syntax_screen_complete"] = not unmapped
    syntax["mapped_syntax_error_assertion_count"] = len(removed)
    syntax["unmapped_error_assertion_count"] = max(0, failed - len(removed))
    syntax["surviving_assertion_count"] = survived
    syntax["syntax_error_assertion_count"] = failed
    syntax["syntax_rate"] = round(survived / len(original_assertions), 4) if original_assertions else 0.0
    syntax["repaired_sva"] = f"sva_flow/sva/{design}.{ver}.sva"
    syntax["original_sva_backup"] = str(backup.relative_to(REPO))
    data = load_json(iter_path(design, ver), {}) or {}
    data.setdefault("evaluation", {})["nice_syntax_screen"] = syntax
    data["scoring"] = {**(data.get("scoring", {}) or {}), "syntax_rate": syntax["syntax_rate"]}
    write_json(iter_path(design, ver), data)
    return static_result, nice_result, syntax


def parse_cov_report(path):
    if not path.exists():
        return {"instances": []}
    instances = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"\|(?P<prefix>\|--)?(?P<name>[A-Za-z0-9_.$/:-]+)\s+\|(?P<pct>\d+(?:\.\d+)?)% \((?P<covered>\d+)/(?P<total>\d+)\)", line)
        if match:
            instances.append({
                "name": match.group("name"),
                "covered": int(match.group("covered")),
                "total": int(match.group("total")),
                "percent": float(match.group("pct")),
            })
    return {"instances": instances}


def count(summary, section, key):
    return int(summary.get(section, {}).get(key, {}).get("count", 0))


def top_percent(report):
    return float(report.get("instances", [{}])[0].get("percent", 0.0)) if report.get("instances") else 0.0


def build_report(design, ver):
    report_root = REPO / "sva_flow_nice" / f"{design}.{ver}"
    reports = report_root / "reports"
    summary_path = report_root / "coverage_summary.json"
    missing = []
    expected = [
        reports / f"{design}.{ver}.fpv.rpt",
        reports / f"{design}.{ver}.formal_coverage.rpt",
        reports / f"{design}.{ver}.checker_coi.rpt",
        reports / f"{design}.{ver}.checker_proof.rpt",
        summary_path,
    ]
    for path in expected:
        if not path.exists():
            missing.append(str(path.relative_to(REPO)))
    summary = load_json(summary_path, {"assertions": {}, "covers": {}}) or {"assertions": {}, "covers": {}}
    fpv_report = reports / f"{design}.{ver}.fpv.rpt"
    properties = parse_property_results(fpv_report)
    property_summary = summarize_property_results(properties, summary)
    property_findings = analyze_property_results(property_summary)
    assertions = summary.get("assertions", {})
    covers = summary.get("covers", {})
    metrics = {
        "fpv": {
            "assertions": {
                "total": int(assertions.get("total", 0)),
                "proven": count(summary, "assertions", "proven"),
                "cex": count(summary, "assertions", "cex"),
                "ar_cex": count(summary, "assertions", "ar_cex"),
                "undetermined": count(summary, "assertions", "undetermined"),
                "unknown": 0,
                "error": count(summary, "assertions", "error"),
                "unprocessed": count(summary, "assertions", "unprocessed"),
            },
            "covers": {
                "total": int(covers.get("total", 0)),
                "covered": count(summary, "covers", "covered"),
                "unreachable": count(summary, "covers", "unreachable"),
                "ar_covered": count(summary, "covers", "ar_covered"),
                "undetermined": count(summary, "covers", "undetermined"),
                "unknown": 0,
                "error": count(summary, "covers", "error"),
                "unprocessed": count(summary, "covers", "unprocessed"),
            },
        },
        "formal_coverage": parse_cov_report(reports / f"{design}.{ver}.formal_coverage.rpt"),
        "checker_coi": parse_cov_report(reports / f"{design}.{ver}.checker_coi.rpt"),
        "checker_proof": parse_cov_report(reports / f"{design}.{ver}.checker_proof.rpt"),
    }
    fpv_a = metrics["fpv"]["assertions"]
    fpv_c = metrics["fpv"]["covers"]
    iter_data = load_json(iter_path(design, ver), {}) or {}
    generation = iter_data.get("generation", {})
    syntax_screen = iter_data.get("evaluation", {}).get("nice_syntax_screen", {}) or {}
    pattern_classes = generation.get("pattern_classes", [])
    coi_percent = top_percent(metrics["checker_coi"])
    proof_percent = top_percent(metrics["checker_proof"])
    formal_percent = top_percent(metrics["formal_coverage"])
    cover_reachability = (
        fpv_c["covered"] / fpv_c["total"] if fpv_c["total"] else 0.0
    )
    gaps = []
    nice_summary = nice_run_summary(design, ver)
    nice_early_error = nice_summary.get("status") == "nice_early_error"
    if nice_early_error:
        gaps.append("syntax_fail")
    if missing:
        gaps.append("missing_report")
    if fpv_a["cex"] or fpv_a["ar_cex"] or fpv_a["error"]:
        gaps.append("correctness_gap")
    if fpv_a["undetermined"] or fpv_a["unknown"] or fpv_a["unprocessed"]:
        gaps.append("undetermined_gap")
    if coi_percent < 95:
        gaps.append("coi_gap")
    if proof_percent < 90:
        gaps.append("proof_gap")
    if formal_percent < 90:
        gaps.append("formal_gap")
    if fpv_c["unreachable"]:
        gaps.append("vacuity_gap")
    if not gaps:
        gaps.append("none")

    root_causes = []
    next_targets = []
    if nice_early_error:
        root_causes.append({
            "gap": "syntax_fail",
            "evidence": "; ".join(nice_summary.get("early_error_excerpt", [])[:6]),
            "likely_cause": "JasperGold analyze/elaboration found invalid SVA/SystemVerilog before report generation.",
        })
        next_targets.append({
            "target_metric": "syntax_rate",
            "priority": "blocking",
            "recommendation": "Remove or repair assertion(s) mapped from NICE syntax/elaboration errors, then rerun NICE before FPV scoring.",
            "candidate_patterns": ["syntax_screen_repair"],
        })
    if missing:
        root_causes.append({
            "gap": "missing_report",
            "evidence": f"Missing report artifacts: {', '.join(missing)}.",
            "likely_cause": "NICE/JasperGold did not complete or report collection failed.",
        })
    if "correctness_gap" in gaps or "undetermined_gap" in gaps:
        root_causes.append({
            "gap": "correctness_or_proof_completion",
            "evidence": (
                f"Assertions proven {fpv_a['proven']}/{fpv_a['total']}; "
                f"cex/ar_cex/error {fpv_a['cex']}/{fpv_a['ar_cex']}/{fpv_a['error']}; "
                f"undetermined/unprocessed {fpv_a['undetermined']}/{fpv_a['unprocessed']}."
            ),
            "likely_cause": "One or more obligations are inaccurate, too broad, or too expensive to complete.",
        })
        next_targets.append({
            "target_metric": "correctness",
            "priority": "blocking",
            "recommendation": "Repair or decompose failing and undetermined obligations before optimizing coverage.",
            "candidate_patterns": ["branch_specific_assertion", "decomposed_next_state_relation"],
        })
    if "coi_gap" in gaps:
        root_causes.append({
            "gap": "coi_gap",
            "evidence": f"Top checker COI is {coi_percent}% with generated pattern classes {pattern_classes}.",
            "likely_cause": "Current properties do not structurally observe enough uncovered state, branches, or datapath outputs.",
        })
        next_targets.append({
            "target_metric": "checker_coi",
            "priority": "high",
            "recommendation": "Add requirement-backed properties that reference currently unobserved state, branch controls, and datapath results.",
            "candidate_patterns": ["control_equation", "data_integrity", "boundary_behavior"],
        })
    if "proof_gap" in gaps:
        root_causes.append({
            "gap": "proof_gap",
            "evidence": f"Top checker proof is {proof_percent}% versus COI {coi_percent}%.",
            "likely_cause": "Observed logic is not sufficiently required by causal proof obligations.",
        })
        next_targets.append({
            "target_metric": "checker_proof",
            "priority": "high",
            "recommendation": "Prefer causal next-state, result-capture, and end-to-end obligations over shallow aliases.",
            "candidate_patterns": ["causal_next_state", "data_integrity", "complete_next_state_relation"],
        })
    if "formal_gap" in gaps:
        root_causes.append({
            "gap": "formal_gap",
            "evidence": (
                f"Top formal coverage is {formal_percent}%; cover reachability is "
                f"{round(cover_reachability, 4)}."
            ),
            "likely_cause": "Properties may prove locally without exercising broad top-level behavior or remaining boundary cases.",
        })
        next_targets.append({
            "target_metric": "formal_coverage",
            "priority": "high",
            "recommendation": "Map assertions to uncovered top-level behavior and add representative legal boundary obligations.",
            "candidate_patterns": ["end_to_end_completion", "boundary_behavior", "coverage_item_mapping"],
        })
    if "vacuity_gap" in gaps:
        root_causes.append({
            "gap": "vacuity_gap",
            "evidence": f"Unreachable covers: {fpv_c['unreachable']}/{fpv_c['total']}.",
            "likely_cause": "One or more manual covers or assertion preconditions are infeasible under the formal harness.",
        })
        next_targets.append({
            "target_metric": "non_vacuity",
            "priority": "high",
            "recommendation": "Replace infeasible reset-conditioned or over-specific scenarios with reachable operational sequences.",
            "candidate_patterns": ["operational_cover", "antecedent_reachability"],
        })
    if not root_causes:
        root_causes.append({
            "gap": "none",
            "evidence": (
                f"COI/proof/formal are {coi_percent}%/{proof_percent}%/{formal_percent}%; "
                f"assertions proven {fpv_a['proven']}/{fpv_a['total']}."
            ),
            "likely_cause": "No blocking report gap remains.",
        })
    report = {
        "design": design,
        "version": ver,
        "report_dir": f"sva_flow_nice/{design}.{ver}/reports",
        "missing_reports": missing,
        "syntax_screen": syntax_screen,
        "metrics": metrics,
        "property_trajectory": {
            "source_report": str(fpv_report.relative_to(REPO)) if fpv_report.exists() else None,
            "properties": properties,
            "summary": property_summary,
            "analysis": property_findings,
        },
        "gap_classification": gaps,
        "root_causes": root_causes,
        "next_generation_targets": next_targets,
        "nice_run": nice_summary,
        "skill_feedback": [
            {
                "generation_metadata_complete": generation.get("metadata_complete", False),
                "pattern_classes": pattern_classes,
                "assertion_count": len(generation.get("assertions", [])),
                "cover_count": len(generation.get("covers", [])),
                "syntax_rate": syntax_screen.get("syntax_rate"),
                "syntax_removed_assertions": syntax_screen.get("removed_assertions", []),
                "metric_snapshot": {
                    "checker_coi": coi_percent,
                    "checker_proof": proof_percent,
                    "formal_coverage": formal_percent,
                    "cover_reachability": round(cover_reachability, 4),
                },
            }
        ],
    }
    write_json(report_path(design, ver), report)
    return report


def score_candidate(static_result, nice_result, report):
    metrics = report["metrics"]
    fpv_a = metrics["fpv"]["assertions"]
    fpv_c = metrics["fpv"]["covers"]
    iter_data = load_json(iter_path(report["design"], report["version"]), {}) or {}
    syntax_screen = iter_data.get("evaluation", {}).get("nice_syntax_screen", {}) or {}
    syntax_rate = float(syntax_screen.get("syntax_rate", 0.0))
    syntax_screen_complete = bool(
        syntax_screen.get("syntax_screen_complete", not syntax_screen.get("unmapped_errors"))
    )
    syntax_original = int(syntax_screen.get("original_assertion_count", 0))
    syntax_failed = int(syntax_screen.get("syntax_error_assertion_count", 0))
    syntax_surviving = int(syntax_screen.get("surviving_assertion_count", 0))
    fpv_pass_rate = (
        fpv_a["proven"] / fpv_a["total"] if fpv_a["total"] else 0.0
    )
    cover_reach = fpv_c["covered"] / fpv_c["total"] if fpv_c["total"] else 0.0
    scoring = {
        "syntax_rate": round(syntax_rate, 4),
        "syntax_pass": round(syntax_rate, 4),
        "syntax_screen_complete": syntax_screen_complete,
        "syntax_total_assertions": syntax_original,
        "syntax_failed_assertions": syntax_failed,
        "syntax_surviving_assertions": syntax_surviving,
        "fpv_assertion_pass_rate": round(fpv_pass_rate, 4),
        "fpv_assertions_proven": int(fpv_a.get("proven", 0)),
        "fpv_assertions_total": int(fpv_a.get("total", 0)),
        "fpv_assertions_cex": int(fpv_a.get("cex", 0)) + int(fpv_a.get("ar_cex", 0)) + int(fpv_a.get("error", 0)),
        "fpv_assertions_undetermined": int(fpv_a.get("undetermined", 0)) + int(fpv_a.get("unknown", 0)) + int(fpv_a.get("unprocessed", 0)),
        "checker_coi_norm": round(top_percent(metrics["checker_coi"]) / 100, 4),
        "checker_proof_norm": round(top_percent(metrics["checker_proof"]) / 100, 4),
        "formal_coverage_norm": round(top_percent(metrics["formal_coverage"]) / 100, 4),
        "cover_reachability_diagnostic": round(cover_reach, 4),
        "cover_reachability": round(cover_reach, 4),
    }
    score = (
        SCORE_WEIGHTS["syntax_rate"] * scoring["syntax_rate"]
        + SCORE_WEIGHTS["checker_coi_norm"] * scoring["checker_coi_norm"]
        + SCORE_WEIGHTS["checker_proof_norm"] * scoring["checker_proof_norm"]
        + SCORE_WEIGHTS["formal_coverage_norm"] * scoring["formal_coverage_norm"]
    )
    scoring["score"] = round(score, 4)
    scoring["promotable"] = bool(
        syntax_screen_complete
        and
        syntax_surviving > 0
        and nice_result.returncode == 0
        and not report.get("missing_reports")
        and fpv_a["total"] > 0
    )
    return scoring


def apply_convergence_policy(design, base_ref, ver, scoring):
    if not base_ref:
        scoring["convergence"] = {
            "policy": "preserve_valid_core_then_extend",
            "applied": False,
            "reason": "no_base_report_reference",
        }
        return scoring

    candidate_generation = extracted_generation(design, ver)
    candidate_names = assertion_names(candidate_generation)
    core_names = set(base_ref.get("core_assertions", set()))
    inherited = sorted(core_names & candidate_names)
    deprecated = sorted(core_names - candidate_names)
    new_assertions = sorted(candidate_names - core_names)
    retention_rate = len(inherited) / len(core_names) if core_names else 1.0
    semantic_match = candidate_semantically_matches_base(design, base_ref["version"], ver)

    regressions = {}
    for metric in (
        "score",
        "checker_coi_norm",
        "checker_proof_norm",
        "formal_coverage_norm",
    ):
        base_value = float(base_ref.get(metric, 0.0))
        candidate_value = float(scoring.get(metric, 0.0))
        delta = candidate_value - base_value
        if delta < -DEFAULT_REGRESSION_TOLERANCE:
            regressions[metric] = {
                "base": round(base_value, 4),
                "candidate": round(candidate_value, 4),
                "delta": round(delta, 4),
            }

    ignored_regressions = {}
    if semantic_match and retention_rate == 1.0 and regressions:
        ignored_regressions = regressions
        regressions = {}

    convergence_ok = retention_rate == 1.0 and not regressions
    scoring["convergence"] = {
        "policy": "preserve_valid_core_then_extend",
        "applied": True,
        "promotion_effect": "diagnostic_only",
        "base_version": base_ref["version"],
        "regression_tolerance": DEFAULT_REGRESSION_TOLERANCE,
        "semantic_equivalent_to_base": semantic_match,
        "excluded_base_assertions": base_ref.get("excluded_assertions", {}),
        "previous_valid_assertion_count": len(core_names),
        "inherited_assertion_count": len(inherited),
        "new_assertion_count": len(new_assertions),
        "deprecated_assertion_count": len(deprecated),
        "assertion_retention_rate": round(retention_rate, 4),
        "deprecated_assertions": deprecated,
        "new_assertions": new_assertions,
        "metric_regressions": regressions,
        "ignored_metric_regressions": ignored_regressions,
        "convergence_promotable": convergence_ok,
    }
    scoring["assertion_retention_rate"] = round(retention_rate, 4)
    scoring["new_assertion_count"] = len(new_assertions)
    scoring["deprecated_assertion_count"] = len(deprecated)
    reasons = []
    if retention_rate != 1.0:
        reasons.append("inherited_assertion_retention_below_100_percent")
    if regressions:
        reasons.append("metric_regression_vs_base")
    scoring["promotion_blocked_by_convergence_policy"] = []
    scoring["convergence_diagnostics"] = reasons
    return scoring


def update_iter_after_eval(design, ver, static_result, nice_result, report, scoring):
    data = load_json(iter_path(design, ver), {}) or {}
    evaluation = data.get("evaluation", {}) or {}
    evaluation["local_static"] = load_json(ROOT / "output" / f"{design}.{ver}" / "evaluation.json", {}) or {}
    evaluation["nice_fpv"] = {
        "status": "evaluated" if scoring["promotable"] else "unusable",
        "report_dir": f"sva_flow_nice/{design}.{ver}/reports",
        "run_returncode": nice_result.returncode,
        "nice_run": f"sva_flow/output/{design}.{ver}/nice_run.json",
        "assertions": {
            "proven": scoring.get("fpv_assertions_proven"),
            "total": scoring.get("fpv_assertions_total"),
            "pass_rate": scoring.get("fpv_assertion_pass_rate"),
            "cex_or_error": scoring.get("fpv_assertions_cex"),
            "undetermined_or_unprocessed": scoring.get("fpv_assertions_undetermined"),
        },
    }
    if nice_result.returncode != 0:
        evaluation["nice_fpv"]["failure_reason"] = nice_result.stderr[-2000:] or nice_result.stdout[-2000:]
    data["evaluation"] = evaluation
    data["report_analysis"] = f"sva_flow/log/{design}.{ver}.report.json"
    data["scoring"] = scoring
    write_json(iter_path(design, ver), data)


def select_best(design, versions):
    rows = []
    for ver in versions:
        data = load_json(iter_path(design, ver), {}) or {}
        report = load_json(report_path(design, ver), {}) or {}
        scoring = data.get("scoring", {})
        metrics = report.get("metrics", {}).get("fpv", {})
        assertions = metrics.get("assertions", {})
        covers = metrics.get("covers", {})
        rows.append({
            "version": ver,
            "promotable": bool(scoring.get("promotable")),
            "score": float(scoring.get("score", 0.0)),
            "syntax_rate": float(scoring.get("syntax_rate", scoring.get("syntax_pass", 0.0))),
            "syntax_failed_assertions": int(scoring.get("syntax_failed_assertions", 0)),
            "syntax_surviving_assertions": int(scoring.get("syntax_surviving_assertions", 0)),
            "assertion_retention_rate": float(scoring.get("assertion_retention_rate", 1.0)),
            "new_assertion_count": int(scoring.get("new_assertion_count", 0)),
            "deprecated_assertion_count": int(scoring.get("deprecated_assertion_count", 0)),
            "promotion_blocked_by_convergence_policy": scoring.get("promotion_blocked_by_convergence_policy", []),
            "fpv_assertion_pass_rate": float(scoring.get("fpv_assertion_pass_rate", 0.0)),
            "checker_coi_norm": float(scoring.get("checker_coi_norm", 0.0)),
            "checker_proof_norm": float(scoring.get("checker_proof_norm", 0.0)),
            "formal_coverage_norm": float(scoring.get("formal_coverage_norm", 0.0)),
            "cover_reachability": float(scoring.get("cover_reachability", 0.0)),
            "assertions_proven": int(assertions.get("proven", 0)),
            "assertions_total": int(assertions.get("total", 0)),
            "assertions_cex": int(assertions.get("cex", 0)) + int(assertions.get("ar_cex", 0)) + int(assertions.get("error", 0)),
            "assertions_undetermined": int(assertions.get("undetermined", 0)) + int(assertions.get("unknown", 0)) + int(assertions.get("unprocessed", 0)),
            "covers_unreachable": int(covers.get("unreachable", 0)),
            "gap_classification": report.get("gap_classification", []),
        })
    promotable = [r for r in rows if r["promotable"]]
    if not promotable:
        return None, rows
    best = max(
        promotable,
        key=lambda r: (
            r["score"],
            r["checker_proof_norm"],
            r["formal_coverage_norm"],
            r["checker_coi_norm"],
            r["syntax_rate"],
            r["assertions_proven"],
            r["fpv_assertion_pass_rate"],
            -r["assertions_total"],
        ),
    )
    return best, rows


def promote(design, best_ver, next_major):
    next_ver = version(next_major)
    shutil.copy2(sva_path(design, best_ver), sva_path(design, next_ver))
    if bind_path(design, best_ver).exists():
        shutil.copy2(bind_path(design, best_ver), bind_path(design, next_ver))
    if report_path(design, best_ver).exists():
        promoted_report = load_json(report_path(design, best_ver), {}) or {}
        promoted_report["version"] = next_ver
        promoted_report["promoted_from"] = best_ver
        write_json(report_path(design, next_ver), promoted_report)
    best_iter = load_json(iter_path(design, best_ver), {}) or {}
    promoted_iter = dict(best_iter)
    promoted_iter["base_version"] = best_ver
    promoted_iter["target_version"] = next_ver
    promoted_iter["promoted_from"] = best_ver
    promoted_iter["promoted_to"] = None
    write_json(iter_path(design, next_ver), promoted_iter)
    for path in ROOT.glob(f"log/{design}.v*.iter.json"):
        data = load_json(path, {}) or {}
        if data.get("target_version") == best_ver:
            data["promoted_to"] = next_ver
            write_json(path, data)
    return next_ver


def write_skill_evidence(design, base_major, rows, promoted_from, promoted_to=None):
    base_ver = version(base_major)
    candidates = []
    for row in rows:
        ver = row["version"]
        data = load_json(iter_path(design, ver), {}) or {}
        report = load_json(report_path(design, ver), {}) or {}
        property_trajectory = report.get("property_trajectory", {})
        property_results = (
            property_trajectory
            if isinstance(property_trajectory, list)
            else property_trajectory.get("properties", [])
        )
        # Agent-authored report artifacts may preserve the raw Jasper fields
        # without the parser's derived naming fields.  Derive those fields here
        # so both report shapes remain usable as round-level skill evidence.
        normalized_property_results = []
        for prop in property_results or []:
            prop = dict(prop)
            name = prop.get("name", "")
            suffix = re.search(r":(precondition|witness)(\d+)$", name)
            base_name = name[:suffix.start()] if suffix else name
            prop.setdefault("base_name", base_name)
            prop.setdefault("leaf_name", base_name.rsplit(".", 1)[-1])
            if prop.get("kind") == "generated_cover":
                prop.setdefault(
                    "generated_kind",
                    suffix.group(1) if suffix else "generated",
                )
            normalized_property_results.append(prop)
        assertion_analysis = analyze_assertions(
            normalized_property_results,
            data.get("generation", {}),
        )
        candidates.append({
            "version": ver,
            "role": "promoted" if ver == promoted_from else ("failed" if not row["promotable"] else "non_promoted_pass"),
            "promoted": ver == promoted_from,
            "promotable": row["promotable"],
            "score": row["score"],
            "syntax_rate": row.get("syntax_rate"),
            "diversity_strategy": data.get("diversity_strategy", {}),
            "generation": data.get("generation", {}),
            "scoring": data.get("scoring", {}),
            "gap_classification": report.get("gap_classification", []),
            "root_causes": report.get("root_causes", []),
            "next_generation_targets": report.get("next_generation_targets", []),
            "skill_feedback": report.get("skill_feedback", []),
            "property_trajectory": {
                "summary": (
                    property_trajectory.get("summary", {})
                    if isinstance(property_trajectory, dict) else {}
                ),
                "analysis": (
                    property_trajectory.get("analysis", [])
                    if isinstance(property_trajectory, dict) else []
                ),
                "full_trajectory": f"sva_flow/log/{design}.{ver}.report.json#/property_trajectory",
            },
            "assertion_analysis": assertion_analysis,
            "artifacts": {
                "iter": f"sva_flow/log/{design}.{ver}.iter.json",
                "report": f"sva_flow/log/{design}.{ver}.report.json",
                "sva": f"sva_flow/sva/{design}.{ver}.sva",
                "bind": f"sva_flow/bind/{design}.{ver}.bind.sv",
            },
        })
    pattern_evidence = aggregate_patterns(candidates)
    promoted_candidate = next(
        (candidate for candidate in candidates if candidate["promoted"]),
        None,
    )
    promoted_scoring = promoted_candidate.get("scoring", {}) if promoted_candidate else {}
    candidate_comparison = []
    assertion_names_by_version = {
        candidate["version"]: {
            item.get("qualified_name", item.get("name"))
            for item in candidate.get("generation", {}).get("assertions", [])
            if item.get("name")
        }
        for candidate in candidates
    }
    for candidate in candidates:
        scoring = candidate.get("scoring", {})
        other_names = set().union(*[
            names
            for version_name, names in assertion_names_by_version.items()
            if version_name != candidate["version"]
        ])
        unique_assertions = [
            item
            for item in candidate.get("generation", {}).get("assertions", [])
            if item.get("qualified_name", item.get("name")) not in other_names
        ]
        other_candidates = [
            other for other in candidates if other["version"] != candidate["version"]
        ]
        unique_metric_effect = {}
        for metric in ("score", "checker_coi_norm", "checker_proof_norm", "formal_coverage_norm"):
            value = float(scoring.get(metric, 0.0))
            other_values = [
                float(other.get("scoring", {}).get(metric, 0.0))
                for other in other_candidates
            ]
            other_average = sum(other_values) / len(other_values) if other_values else 0.0
            unique_metric_effect[metric] = {
                "candidate": round(value, 4),
                "other_candidate_average": round(other_average, 4),
                "delta": round(value - other_average, 4),
            }
        candidate_comparison.append({
            "version": candidate["version"],
            "role": candidate["role"],
            "score": scoring.get("score"),
            "score_delta_vs_promoted": round(
                float(scoring.get("score", 0.0)) - float(promoted_scoring.get("score", 0.0)),
                4,
            ) if promoted_candidate else None,
            "syntax_rate": scoring.get("syntax_rate"),
            "syntax_failed_assertions": scoring.get("syntax_failed_assertions"),
            "syntax_surviving_assertions": scoring.get("syntax_surviving_assertions"),
            "fpv_assertion_pass_rate": scoring.get("fpv_assertion_pass_rate"),
            "fpv_assertions_proven": scoring.get("fpv_assertions_proven"),
            "fpv_assertions_total": scoring.get("fpv_assertions_total"),
            "fpv_assertions_cex": scoring.get("fpv_assertions_cex"),
            "fpv_assertions_undetermined": scoring.get("fpv_assertions_undetermined"),
            "checker_coi_norm": scoring.get("checker_coi_norm"),
            "checker_proof_norm": scoring.get("checker_proof_norm"),
            "formal_coverage_norm": scoring.get("formal_coverage_norm"),
            "cover_reachability": scoring.get("cover_reachability"),
            "assertion_retention_rate": scoring.get("assertion_retention_rate"),
            "new_assertion_count": scoring.get("new_assertion_count"),
            "deprecated_assertion_count": scoring.get("deprecated_assertion_count"),
            "convergence": scoring.get("convergence"),
            "promotion_blocked_by_convergence_policy": scoring.get("promotion_blocked_by_convergence_policy", []),
            "penalty": scoring.get("penalty"),
            "pattern_classes": sorted({
                assertion["pattern_class"]
                for assertion in candidate.get("assertion_analysis", [])
            }),
            "generation_metadata_complete": candidate.get("generation", {}).get("metadata_complete", False),
            "unique_assertion_families": [
                {
                    "name": item.get("name"),
                    "qualified_name": item.get("qualified_name"),
                    "checker_module": item.get("checker_module"),
                    "pattern_class": item.get("pattern_class"),
                    "temporal_style": item.get("temporal_style"),
                    "signals": item.get("signals", []),
                    "target_metrics": item.get("target_metrics", []),
                }
                for item in unique_assertions
            ],
            "unique_family_metric_effect": unique_metric_effect,
            "failure_or_risk_evidence": (
                (
                    candidate.get("property_trajectory", {}).get("analysis", [])
                    if isinstance(candidate.get("property_trajectory", {}).get("analysis", []), list)
                    else [candidate.get("property_trajectory", {}).get("analysis")]
                    if candidate.get("property_trajectory", {}).get("analysis")
                    else []
                )
                + candidate.get("gap_classification", [])
            ),
        })
    differentiating_patterns = [
        pattern for pattern in pattern_evidence
        if pattern.get("comparison_role") == "differentiating_pattern"
    ]
    evidence = {
        "design": design,
        "major_version": base_ver,
        "minor_versions": [r["version"] for r in rows],
        "promoted_from": promoted_from,
        "promoted_to": promoted_to,
        "skill_extraction_contract": {
            "use_all_candidates": True,
            "positive_evidence": "promoted candidate and report-backed metric gains",
            "negative_evidence": "failed and non-promoted candidates with report-backed generalizable failure modes",
            "do_not_learn_from": "single candidate in isolation or case-specific signal names",
            "minimum_candidate_support": 2,
            "assertion_learning_rule": "Use generalized_assertion_pattern_evidence only; property names remain trajectory evidence and must not be copied into SKILL.md.",
        },
        "generalized_assertion_pattern_evidence": pattern_evidence,
        "candidate_metric_comparison": candidate_comparison,
        "skill_update_recommendations": {
            "positive_pattern_candidates": [
                pattern for pattern in differentiating_patterns
                if pattern.get("comparative_metric_effect", {}).get("score", {}).get("delta", 0) > 0
            ],
            "negative_or_neutral_pattern_candidates": [
                pattern for pattern in differentiating_patterns
                if pattern.get("comparative_metric_effect", {}).get("score", {}).get("delta", 0) <= 0
            ],
            "candidate_failures_and_risks": [
                comparison for comparison in candidate_comparison
                if comparison["role"] == "failed"
                or comparison["penalty"]
                or comparison["failure_or_risk_evidence"]
            ],
            "promoted_unique_property_evidence": next(
                (
                    comparison
                    for comparison in candidate_comparison
                    if comparison["role"] == "promoted"
                ),
                None,
            ),
            "non_promoted_unique_property_evidence": [
                comparison
                for comparison in candidate_comparison
                if comparison["role"] != "promoted"
            ],
        },
        "candidates": candidates,
    }
    write_json(skill_evidence_path(design, base_ver), evidence)
    return f"sva_flow/log/{design}.{base_ver}.skill_evidence.json"


def write_pending_skill_update(design, base_major, skill_evidence):
    base_ver = version(base_major)
    evidence = load_json(REPO / skill_evidence, {}) or {}
    candidates = evidence.get("candidates", [])
    task = {
        "design": design,
        "major_version": base_ver,
        "status": "pending",
        "skill": ".codex/skills/sva-gen/SKILL.md",
        "skill_sha256_before": file_sha256(skill_path()),
        "skill_sha256_after": None,
        "evidence": skill_evidence,
        "required_inputs": [
            candidate.get("artifacts", {}).get("report")
            for candidate in candidates
            if candidate.get("artifacts", {}).get("report")
        ],
        "requirements": [
            "Compare the promoted candidate against all failed and non-promoted candidates.",
            "Analyze assertion retention, new assertion count, deprecated assertions, and metric regressions against the base major version.",
            "Update SKILL.md with reusable report-backed positive patterns and anti-patterns.",
            "Cite at least two candidate report artifacts from this round.",
            "Record one positive pattern and one anti-pattern or neutral-pattern guardrail.",
            "Do not continue to the next major round until this task is completed.",
        ],
        "suggested_evidence": evidence.get("skill_update_recommendations", {}),
        "generation_metadata_quality": [
            {
                "version": candidate.get("version"),
                "metadata_complete": candidate.get("generation", {}).get("metadata_complete", False),
                "assertion_count": len(candidate.get("generation", {}).get("assertions", [])),
                "cover_count": len(candidate.get("generation", {}).get("covers", [])),
                "pattern_classes": candidate.get("generation", {}).get("pattern_classes", []),
                "cover_pattern_classes": candidate.get("generation", {}).get("cover_pattern_classes", []),
            }
            for candidate in candidates
        ],
    }
    write_json(skill_update_path(design, base_ver), task)
    return f"sva_flow/log/{design}.{base_ver}.skill_update.json"


def acknowledge_skill_update(design, base_major, summary, metric_impact, positive, antipattern, evidence_refs):
    base_ver = version(base_major)
    path = skill_update_path(design, base_ver)
    task = load_json(path, {}) or {}
    if not task:
        raise SystemExit(f"no pending skill update exists for {design} {base_ver}")
    if task.get("status") == "completed":
        raise SystemExit(f"skill update for {design} {base_ver} is already completed")
    before = task.get("skill_sha256_before")
    after = file_sha256(skill_path())
    if not after or after == before:
        raise SystemExit(
            f"SKILL.md has not changed since {base_ver} evidence was generated; "
            "apply a report-backed skill update before acknowledging it"
        )
    if not summary.strip():
        raise SystemExit("--skill-update-summary is required when acknowledging a skill update")
    if not metric_impact.strip():
        raise SystemExit("--skill-update-impact is required when acknowledging a skill update")
    if not positive.strip():
        raise SystemExit("--skill-update-positive is required when acknowledging a skill update")
    if not antipattern.strip():
        raise SystemExit("--skill-update-antipattern is required when acknowledging a skill update")
    if len(summary.strip()) < 60 or len(positive.strip()) < 30 or len(antipattern.strip()) < 30:
        raise SystemExit(
            "skill update summary, positive pattern, and anti-pattern/neutral guardrail "
            "must contain substantive report-backed guidance"
        )
    references = [item.strip() for item in evidence_refs.split(",") if item.strip()]
    allowed_references = set(task.get("required_inputs", []))
    if len(set(references)) < 2 or not set(references).issubset(allowed_references):
        raise SystemExit(
            "--skill-update-evidence must cite at least two report artifacts listed in "
            "the pending skill update task"
        )
    allowed_impacts = {
        "checker_coi", "checker_proof", "formal_coverage", "non_vacuity", "correctness"
    }
    impacts = [item.strip() for item in metric_impact.split(",") if item.strip()]
    if not impacts or not set(impacts).issubset(allowed_impacts):
        raise SystemExit(
            "--skill-update-impact must contain only checker_coi, checker_proof, "
            "formal_coverage, non_vacuity, or correctness"
        )
    task["status"] = "completed"
    task["skill_sha256_after"] = after
    task["summary"] = summary.strip()
    task["positive_pattern"] = positive.strip()
    task["anti_or_neutral_pattern"] = antipattern.strip()
    task["evidence_references"] = references
    task["intended_metric_impact"] = impacts
    write_json(path, task)

    hist = load_json(history_path(design), {}) or {}
    found = False
    for round_data in hist.get("major_rounds", []):
        if round_data.get("major_version") == base_ver:
            round_data["skill_updated"] = True
            round_data["skill_update"] = f"sva_flow/log/{design}.{base_ver}.skill_update.json"
            found = True
            break
    if not found and hist:
        raise SystemExit(f"history has no completed evaluation round for {base_ver}")
    if hist:
        write_json(history_path(design), hist)
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return str(path)


def update_history(design, base_major, next_ver, rows, promoted_from, skill_evidence, skill_update):
    hist = load_json(history_path(design), None)
    if hist is None:
        hist = {"design": design, "best_version": None, "best_score": 0.0, "end_reason": None, "major_rounds": [], "best_metrics": {}}
    hist["major_rounds"] = [r for r in hist.get("major_rounds", []) if r.get("major_version") != version(base_major)]
    hist["major_rounds"].append({
        "major_version": version(base_major),
        "minors": [
            {
                "version": r["version"],
                "fpv": "evaluated" if r["promotable"] else "unusable",
                "score": r["score"],
                "syntax_rate": r.get("syntax_rate"),
                "syntax_failed_assertions": r.get("syntax_failed_assertions", 0),
                "fpv_assertion_pass_rate": r.get("fpv_assertion_pass_rate", 0.0),
                "promoted": r["version"] == promoted_from,
                "assertion_retention_rate": r.get("assertion_retention_rate", 1.0),
                "new_assertion_count": r.get("new_assertion_count", 0),
                "deprecated_assertion_count": r.get("deprecated_assertion_count", 0),
                "promotion_blocked_by_convergence_policy": r.get("promotion_blocked_by_convergence_policy", []),
                "gap_classification": r.get("gap_classification", []),
                "assertions_cex": r.get("assertions_cex", 0),
                "assertions_undetermined": r.get("assertions_undetermined", 0),
                "covers_unreachable": r.get("covers_unreachable", 0),
            }
            for r in rows
        ],
        "promoted_to": next_ver,
        "skill_evidence": skill_evidence,
        "skill_update": skill_update,
        "skill_updated": False,
    })
    best_report = load_json(report_path(design, next_ver), None)
    if best_report is None:
        # Promoted major reuses the minor report metrics.
        promoted_from = None
        for r in rows:
            it = load_json(iter_path(design, r["version"]), {}) or {}
            if it.get("promoted_to") == next_ver:
                promoted_from = r["version"]
                break
        best_report = load_json(report_path(design, promoted_from), {}) if promoted_from else {}
    metrics = best_report.get("metrics", {})
    fpv = metrics.get("fpv", {})
    assertions = fpv.get("assertions", {})
    hist["best_version"] = next_ver
    best_row = max(rows, key=lambda r: r["score"] if r["promotable"] else -1)
    hist["best_score"] = best_row["score"]
    hist["best_metrics"] = {
        "assertions_proven": f"{assertions.get('proven', 0)}/{assertions.get('total', 0)}",
        "checker_coi": top_percent(metrics.get("checker_coi", {})),
        "checker_proof": top_percent(metrics.get("checker_proof", {})),
        "formal_coverage": top_percent(metrics.get("formal_coverage", {})),
        "cover_reachability": best_row["cover_reachability"],
    }
    hist["end_reason"] = "max_major_reached" if next_ver == "v10" else None
    write_json(history_path(design), hist)


def evaluate_round(design, base_major, attempts, config, remote_timeout, collect_only=False):
    base_ver = version(base_major)
    versions = minor_versions(base_major, attempts)
    base_ref = base_convergence_reference(design, base_ver)

    for ver in versions:
        print(json.dumps({"event": "candidate_start", "design": design, "version": ver}, indent=2), flush=True)
        ensure_candidate_files(design, ver, base_ver)
        generation = enrich_generation_metadata(design, ver)
        if not generation.get("metadata_complete"):
            raise SystemExit(
                f"candidate {ver} has no extractable assertion generation metadata; "
                "use labeled assert property statements and complete generation intent"
            )
    enforce_candidate_diversity(design, base_ver, versions)

    def evaluate_candidate(ver):
        static_result, nice_result, syntax_screen = run_syntax_screen_and_repair(
            design,
            ver,
            config,
            remote_timeout,
            collect_only=collect_only,
        )
        return static_result, nice_result, syntax_screen

    results = {}
    with ThreadPoolExecutor(max_workers=attempts, thread_name_prefix=f"{design}-{base_ver}") as executor:
        futures = {executor.submit(evaluate_candidate, ver): ver for ver in versions}
        for future in as_completed(futures):
            ver = futures[future]
            static_result, nice_result, syntax_screen = future.result()
            results[ver] = (static_result, nice_result, syntax_screen)
            print(json.dumps({
                "event": "candidate_evaluation_complete",
                "version": ver,
                "static_returncode": static_result.returncode,
                "nice_returncode": nice_result.returncode,
                "syntax_rate": syntax_screen.get("syntax_rate"),
                "syntax_removed_assertions": syntax_screen.get("removed_assertions", []),
            }, indent=2), flush=True)

    print(json.dumps({
        "event": "all_candidate_evaluations_complete",
        "design": design,
        "base_major": base_ver,
        "versions": versions,
    }, indent=2), flush=True)

    for ver in versions:
        static_result, nice_result, syntax_screen = results[ver]
        report = build_report(design, ver)
        scoring = score_candidate(static_result, nice_result, report)
        scoring = apply_convergence_policy(design, base_ref, ver, scoring)
        update_iter_after_eval(design, ver, static_result, nice_result, report, scoring)
        print(json.dumps({"version": ver, "static_rc": static_result.returncode, "nice_rc": nice_result.returncode, "scoring": scoring}, indent=2), flush=True)
    best, rows = select_best(design, versions)
    if not best:
        skill_evidence = write_skill_evidence(design, base_major, rows, None)
        skill_update = write_pending_skill_update(design, base_major, skill_evidence)
        hist = load_json(history_path(design), {"design": design, "major_rounds": []})
        hist["end_reason"] = f"no_promotable_candidate_after_{base_ver}"
        hist["last_skill_evidence"] = skill_evidence
        hist["last_skill_update"] = skill_update
        write_json(history_path(design), hist)
        raise SystemExit(
            f"no promotable candidate found for {base_ver}; skill evidence written to "
            f"{skill_evidence} and required skill update written to {skill_update}"
        )
    next_ver = promote(design, best["version"], base_major + 1)
    skill_evidence = write_skill_evidence(design, base_major, rows, best["version"], next_ver)
    skill_update = write_pending_skill_update(design, base_major, skill_evidence)
    update_history(design, base_major, next_ver, rows, best["version"], skill_evidence, skill_update)
    print(json.dumps({
        "base_major": base_ver,
        "promoted_from": best["version"],
        "promoted_to": next_ver,
        "skill_evidence": skill_evidence,
        "skill_update": skill_update,
        "next_action": (
            f"Update .codex/skills/sva-gen/SKILL.md, then run "
            f"python3 scripts/iterate_sva.py {design} --base-major {base_major} "
            f"--ack-skill-update --skill-update-summary '<reusable guidance>' "
            f"--skill-update-positive '<positive pattern>' "
            f"--skill-update-antipattern '<anti-pattern or neutral guardrail>' "
            f"--skill-update-evidence '<report1>,<report2>' "
            f"--skill-update-impact '<metrics>'"
        ),
        "rows": rows,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description="Run one EvoSVA 3-minor major round over existing generated SVA candidates.")
    parser.add_argument("design")
    parser.add_argument("--base-major", type=int, required=True, help="major version X to evaluate vX.1..vX.N and promote to vX+1")
    parser.add_argument("--attempts", type=int, choices=[DEFAULT_ATTEMPTS], default=DEFAULT_ATTEMPTS, help="minor attempts per major round; fixed at 3")
    parser.add_argument("--stop-major", type=int, default=DEFAULT_STOP_MAJOR, help="target final major version; default v10")
    parser.add_argument("--config", default=str(ROOT / "config" / "nice.json"), help="NICE SSH config path")
    parser.add_argument("--remote-timeout", type=int, default=1800)
    parser.add_argument("--prepare-only", action="store_true", help="write vX.1..vX.N iter skeletons and exit")
    parser.add_argument("--collect-only", action="store_true", help="collect existing NICE reports instead of rerunning JasperGold")
    parser.add_argument("--ack-skill-update", action="store_true", help="verify and record the required round-level SKILL.md update")
    parser.add_argument("--skill-update-summary", default="", help="reusable positive/negative guidance extracted from the round")
    parser.add_argument("--skill-update-impact", default="", help="comma-separated intended metric impacts")
    parser.add_argument("--skill-update-positive", default="", help="report-backed positive reusable pattern")
    parser.add_argument("--skill-update-antipattern", default="", help="report-backed anti-pattern or neutral-pattern guardrail")
    parser.add_argument("--skill-update-evidence", default="", help="comma-separated candidate report artifacts used")
    args = parser.parse_args()

    if args.ack_skill_update:
        acknowledged = acknowledge_skill_update(
            args.design,
            args.base_major,
            args.skill_update_summary,
            args.skill_update_impact,
            args.skill_update_positive,
            args.skill_update_antipattern,
            args.skill_update_evidence,
        )
        print(json.dumps({"status": "skill_update_completed", "artifact": acknowledged}, indent=2))
        return 0

    if args.base_major >= args.stop_major:
        raise SystemExit(f"base major v{args.base_major} is already at or beyond stop major v{args.stop_major}")

    prepared = prepare_round(args.design, args.base_major, args.attempts)
    if args.prepare_only:
        print(json.dumps({"status": "prepared", "base_major": version(args.base_major), "attempts": prepared}, indent=2))
        return 0

    evaluate_round(args.design, args.base_major, args.attempts, args.config, args.remote_timeout, collect_only=args.collect_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
