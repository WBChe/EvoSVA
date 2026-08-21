"""Parse JasperGold FPV summaries and per-property result trajectories."""

import re
from pathlib import Path


RESULT_RE = re.compile(
    r"^\[(?P<index>\d+)\]\s+"
    r"(?P<name>.*?)\s{2,}"
    r"(?P<result>approved|temporary|proven|marked_proven|cex|ar_cex|"
    r"undetermined|unprocessed|error|unreachable|covered|ar_covered)\s{2,}"
    r"(?P<engine>\S+)\s{2,}"
    r"(?P<bound>.*?)\s{2,}"
    r"(?P<time>\d+(?:\.\d+)?)\s+s\s*$"
)
GENERATED_SUFFIX_RE = re.compile(r":(?P<kind>witness|precondition)(?P<number>\d+)$")


def property_identity(name):
    generated = GENERATED_SUFFIX_RE.search(name)
    base_name = name[:generated.start()] if generated else name
    leaf_name = base_name.rsplit(".", 1)[-1]
    if generated:
        kind = "generated_cover"
    elif leaf_name.startswith("a_"):
        kind = "assertion"
    elif leaf_name.startswith("c_"):
        kind = "cover"
    elif leaf_name.startswith("as_"):
        kind = "assumption"
    else:
        kind = "property"
    return {
        "base_name": base_name,
        "leaf_name": leaf_name,
        "kind": kind,
        "origin": "generated" if generated else "manual",
        "generated_kind": generated.group("kind") if generated else None,
    }


def parse_property_results(path):
    path = Path(path)
    if not path.exists():
        return []
    properties = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = RESULT_RE.match(line)
        if not match:
            continue
        identity = property_identity(match.group("name"))
        properties.append({
            "index": int(match.group("index")),
            "name": match.group("name"),
            **identity,
            "result": match.group("result"),
            "engine": match.group("engine"),
            "bound": match.group("bound").strip(),
            "time_seconds": float(match.group("time")),
        })
    return properties


def summarize_property_results(properties, summary_counts=None):
    by_result = {}
    by_kind = {}
    for prop in properties:
        by_result[prop["result"]] = by_result.get(prop["result"], 0) + 1
        by_kind[prop["kind"]] = by_kind.get(prop["kind"], 0) + 1

    failed_results = {"cex", "ar_cex", "undetermined", "unprocessed", "error"}
    failed_assertions = [
        prop for prop in properties
        if prop["kind"] == "assertion" and prop["result"] in failed_results
    ]
    unreachable_manual_covers = [
        prop for prop in properties
        if prop["kind"] == "cover" and prop["result"] == "unreachable"
    ]
    unreachable_generated_covers = [
        prop for prop in properties
        if prop["kind"] == "generated_cover" and prop["result"] == "unreachable"
    ]
    expensive_assertions = sorted(
        [
            prop for prop in properties
            if prop["kind"] == "assertion" and prop["time_seconds"] >= 1.0
        ],
        key=lambda prop: prop["time_seconds"],
        reverse=True,
    )
    summary = {
        "property_count": len(properties),
        "by_result": by_result,
        "by_kind": by_kind,
        "failed_assertions": failed_assertions,
        "unreachable_manual_covers": unreachable_manual_covers,
        "unreachable_generated_covers": unreachable_generated_covers,
        "expensive_assertions": expensive_assertions,
    }
    if summary_counts is not None:
        expected = sum(int(summary_counts.get(kind, {}).get("total", 0)) for kind in ("assertions", "covers"))
        summary["result_table_expected_count"] = expected
        summary["result_table_missing_count"] = max(expected - len(properties), 0)
        summary["assumptions"] = summary_counts.get("assumptions", {})
        summary["trajectory_limitations"] = (
            ["Assumptions are summarized by JasperGold but are not listed as standalone rows in the RESULTS table."]
            if summary_counts.get("assumptions", {}).get("total", 0) else []
        )
    return summary


def analyze_property_results(summary):
    findings = []
    categories = [
        (
            "failed_assertions",
            "assertion_failure",
            "high",
            "Use failing property results and counterexamples as negative trajectory evidence.",
        ),
        (
            "unreachable_manual_covers",
            "manual_cover_unreachable",
            "medium",
            "Review whether each cover describes impossible behavior, missing assumptions, or an RTL reachability gap.",
        ),
        (
            "unreachable_generated_covers",
            "vacuity_risk",
            "medium",
            "Inspect assertion antecedents whose generated witness or precondition covers are unreachable.",
        ),
        (
            "expensive_assertions",
            "proof_cost",
            "low",
            "Preserve correctness while simplifying or decomposing assertions with high proof time.",
        ),
    ]
    for key, classification, severity, recommendation in categories:
        if summary[key]:
            findings.append({
                "classification": classification,
                "severity": severity,
                "property_names": [prop["name"] for prop in summary[key]],
                "recommendation": recommendation,
            })
    return findings
