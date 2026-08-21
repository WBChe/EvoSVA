#!/usr/bin/env python3
"""Finalize EvoSVA rounds from agent-produced report.json artifacts.

This helper exists for workflows where report analysis is delegated to the
EvoSVA report_analysis agent. It deliberately does not call iterate_sva.build_report.
"""

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import iterate_sva as it


ROOT = Path(__file__).resolve().parents[1]


def _load(path, default=None):
    if not Path(path).exists():
        return default
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def score_one(design, version, nice_rc=0, static_rc=0):
    report = _load(it.report_path(design, version), None)
    if report is None:
        raise SystemExit(f"missing agent report: {it.report_path(design, version)}")
    iter_data = _load(it.iter_path(design, version), {}) or {}
    syntax_screen = (
        iter_data.get("evaluation", {}).get("nice_syntax_screen", {}) or {}
    )
    actual_assertion_count = 0
    if it.sva_path(design, version).exists():
        extracted = it.extract_generation_metadata(
            it.sva_path(design, version).read_text(encoding="utf-8"),
            iter_data.get("diversity_strategy", {}) or {},
        )
        actual_assertion_count = len(extracted.get("assertions", []))
    if not syntax_screen:
        generation = iter_data.get("generation", {}) or {}
        if not generation.get("assertions") and it.sva_path(design, version).exists():
            generation = it.enrich_generation_metadata(design, version)
            iter_data = _load(it.iter_path(design, version), {}) or {}
        assertion_count = actual_assertion_count or len(generation.get("assertions", []))
        local_static = iter_data.get("evaluation", {}).get("local_static", {}) or {}
        syntax_ok = (
            local_static.get("evaluation", {}).get("syntax", 1.0) == 1.0
            or local_static.get("syntax", 1.0) == 1.0
        )
        syntax_screen = {
            "mode": "agent_report_no_repair",
            "original_assertion_count": assertion_count,
            "removed_assertions": [],
            "syntax_screen_complete": bool(syntax_ok),
            "syntax_error_assertion_count": 0 if syntax_ok else assertion_count,
            "surviving_assertion_count": assertion_count if syntax_ok else 0,
            "syntax_rate": 1.0 if syntax_ok and assertion_count else 0.0,
        }
        iter_data.setdefault("evaluation", {})["nice_syntax_screen"] = syntax_screen
        _write(it.iter_path(design, version), iter_data)
    elif (
        actual_assertion_count
        and not syntax_screen.get("removed_assertions")
        and int(syntax_screen.get("original_assertion_count", 0)) != actual_assertion_count
    ):
        syntax_screen["original_assertion_count"] = actual_assertion_count
        syntax_screen["surviving_assertion_count"] = actual_assertion_count
        syntax_screen["syntax_error_assertion_count"] = 0
        syntax_screen["syntax_rate"] = 1.0
        iter_data.setdefault("evaluation", {})["nice_syntax_screen"] = syntax_screen
        _write(it.iter_path(design, version), iter_data)
    static_result = SimpleNamespace(returncode=static_rc, stdout="", stderr="")
    nice_result = SimpleNamespace(returncode=nice_rc, stdout="", stderr="")
    missing_reports = report.get("missing_reports", []) or []
    report_gaps = report.get("gap_classification", []) or []
    if missing_reports or "report_gap" in report_gaps:
        scoring = {
            "syntax_rate": float(syntax_screen.get("syntax_rate", 0.0)),
            "syntax_pass": float(syntax_screen.get("syntax_rate", 0.0)),
            "syntax_screen_complete": bool(
                syntax_screen.get("syntax_screen_complete", False)
            ),
            "syntax_total_assertions": int(
                syntax_screen.get("original_assertion_count", 0)
            ),
            "syntax_failed_assertions": int(
                syntax_screen.get("syntax_error_assertion_count", 0)
            ),
            "syntax_surviving_assertions": int(
                syntax_screen.get("surviving_assertion_count", 0)
            ),
            "fpv_assertion_pass_rate": 0.0,
            "fpv_assertions_proven": 0,
            "fpv_assertions_total": 0,
            "fpv_assertions_cex": 0,
            "fpv_assertions_undetermined": 0,
            "checker_coi_norm": 0.0,
            "checker_proof_norm": 0.0,
            "formal_coverage_norm": 0.0,
            "cover_reachability_diagnostic": 0.0,
            "cover_reachability": 0.0,
            "score": 0.0,
            "promotable": False,
            "non_promotable_reasons": ["required NICE reports missing"],
        }
    else:
        scoring = it.score_candidate(static_result, nice_result, report)
    base_version = (_load(it.iter_path(design, version), {}) or {}).get("base_version")
    if (
        scoring.get("promotable")
        and base_version
        and base_version.startswith("v")
        and "." not in base_version
        and base_version != version
    ):
        try:
            base_major = int(base_version[1:])
        except ValueError:
            base_major = None
        if base_major is not None:
            scoring = it.apply_convergence_policy(
                design,
                it.base_convergence_reference(design, base_version),
                version,
                scoring,
            )
    it.update_iter_after_eval(design, version, static_result, nice_result, report, scoring)
    print(json.dumps({"version": version, "scoring": scoring}, indent=2))


def finalize_round(design, base_major, attempts=3):
    versions = it.minor_versions(base_major, attempts)
    for version in versions:
        if not it.report_path(design, version).exists():
            raise SystemExit(f"missing agent report: {it.report_path(design, version)}")
        score_one(design, version)
    eligible = [
        version
        for version in versions
        if (_load(it.iter_path(design, version), {}) or {})
        .get("scoring", {})
        .get("promotable")
    ]
    best, eligible_rows = it.select_best(design, eligible)
    eligible_by_version = {row["version"]: row for row in eligible_rows}
    rows = []
    for version in versions:
        if version in eligible_by_version:
            rows.append(eligible_by_version[version])
            continue
        data = _load(it.iter_path(design, version), {}) or {}
        scoring = data.get("scoring", {}) or {}
        report = _load(it.report_path(design, version), {}) or {}
        rows.append({
            "version": version,
            "promotable": False,
            "score": float(scoring.get("score") or 0.0),
            "syntax_rate": float(scoring.get("syntax_rate") or 0.0),
            "syntax_failed_assertions": int(scoring.get("syntax_failed_assertions") or 0),
            "syntax_surviving_assertions": int(scoring.get("syntax_surviving_assertions") or 0),
            "assertion_retention_rate": 0.0,
            "new_assertion_count": 0,
            "deprecated_assertion_count": 0,
            "promotion_blocked_by_convergence_policy": scoring.get("non_promotable_reasons", []),
            "fpv_assertion_pass_rate": 0.0,
            "checker_coi_norm": 0.0,
            "checker_proof_norm": 0.0,
            "formal_coverage_norm": 0.0,
            "cover_reachability": 0.0,
            "assertions_proven": 0,
            "assertions_total": 0,
            "assertions_cex": 0,
            "assertions_undetermined": 0,
            "covers_unreachable": 0,
            "gap_classification": report.get("gap_classification", []),
        })
    if not best:
        skill_evidence = it.write_skill_evidence(design, base_major, rows, None)
        skill_update = it.write_pending_skill_update(design, base_major, skill_evidence)
        hist = _load(it.history_path(design), {"design": design, "major_rounds": []})
        hist["end_reason"] = f"no_promotable_candidate_after_{it.version(base_major)}"
        hist["last_skill_evidence"] = skill_evidence
        hist["last_skill_update"] = skill_update
        _write(it.history_path(design), hist)
        raise SystemExit(f"no promotable candidate for {it.version(base_major)}")
    next_ver = it.promote(design, best["version"], base_major + 1)
    skill_evidence = it.write_skill_evidence(
        design, base_major, rows, best["version"], next_ver
    )
    skill_update = it.write_pending_skill_update(design, base_major, skill_evidence)
    it.update_history(
        design, base_major, next_ver, rows, best["version"], skill_evidence, skill_update
    )
    print(json.dumps({
        "base_major": it.version(base_major),
        "promoted_from": best["version"],
        "promoted_to": next_ver,
        "skill_evidence": skill_evidence,
        "skill_update": skill_update,
        "rows": rows,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score-one")
    s.add_argument("design")
    s.add_argument("version")
    s.add_argument("--nice-rc", type=int, default=0)
    s.add_argument("--static-rc", type=int, default=0)
    f = sub.add_parser("finalize-round")
    f.add_argument("design")
    f.add_argument("--base-major", type=int, required=True)
    f.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args()
    if args.cmd == "score-one":
        score_one(args.design, args.version, args.nice_rc, args.static_rc)
    else:
        finalize_round(args.design, args.base_major, args.attempts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
