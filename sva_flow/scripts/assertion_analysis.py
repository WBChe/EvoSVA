"""Extract and generalize reusable assertion-generation evidence."""

import re

FAIL_RESULTS = {"cex", "ar_cex", "undetermined", "unprocessed", "error"}
SVA_KEYWORDS = {
    "assert", "assume", "cover", "property", "posedge", "negedge", "disable",
    "iff", "if", "else", "and", "or", "not", "throughout", "within", "intersect",
    "first_match", "strong", "weak", "past", "stable", "rose", "fell", "changed",
    "onehot", "onehot0", "isunknown", "countones", "root",
}


def pattern_class(leaf_name):
    name = leaf_name.lower()
    patterns = [
        ("reset_state", ("reset",)),
        ("state_stability", ("stable", "sticky")),
        ("causal_next_state", ("next", "shift", "load", "latch", "clear", "set", "update", "capture", "state", "iter")),
        ("control_equation", ("equation", "equals", "matches", "alias", "control", "accept", "ack", "output")),
        ("data_integrity", ("data", "conservation", "handoff", "round_in", "xor")),
        ("constant_structure", ("constant", "sparse", "rconst")),
        ("boundary_behavior", ("full", "empty", "ready", "done", "complete", "zero", "last", "boundary")),
    ]
    for pattern, tokens in patterns:
        if any(token in name for token in tokens):
            return pattern
    return "other"


def expression_pattern_class(name, expression):
    lowered = expression.lower()
    named = pattern_class(name)
    if named != "other":
        return named
    if "$stable" in lowered:
        return "state_stability"
    if "|=>" in lowered or "##" in lowered:
        return "causal_next_state"
    if "|->" in lowered:
        return "boundary_behavior"
    if "==" in lowered or "!=" in lowered:
        return "control_equation"
    return "other"


def temporal_style(expression):
    if "|=>" in expression:
        return "nonoverlapped_transition"
    if "|->" in expression:
        return "overlapped_implication"
    if "##" in expression:
        return "sequence"
    return "invariant"


def referenced_signals(expression, checker_ports):
    identifiers = re.findall(r"(?<![$`])\b[A-Za-z_][A-Za-z0-9_$]*\b", expression)
    return sorted({
        identifier
        for identifier in identifiers
        if identifier in checker_ports and identifier.lower() not in SVA_KEYWORDS
    })


def extract_generation_metadata(sva_text, strategy=None):
    """Build generation metadata from labeled inline assert/cover properties."""
    strategy = strategy or {}
    metric_target = strategy.get("metric_target")

    items = {"assertions": [], "covers": []}
    property_pattern = re.compile(
        r"\b(?P<name>[A-Za-z_][A-Za-z0-9_$]*)\s*:\s*"
        r"(?P<kind>assert|assume|cover)\s+property\s*\((?P<expression>.*?)\)\s*;",
        re.S,
    )
    module_pattern = re.compile(
        r"\bmodule\s+(?P<module>[A-Za-z_][A-Za-z0-9_$]*)\s*"
        r"(?:#\s*\(.*?\)\s*)?"
        r"(?P<header>\(.*?\)\s*;)(?P<body>.*?)\bendmodule\b",
        re.S,
    )
    for module_match in module_pattern.finditer(sva_text):
        checker_module = module_match.group("module")
        module_text = module_match.group("header") + module_match.group("body")
        named_properties = {
            name: " ".join(expression.split())
            for name, expression in re.findall(
                r"\bproperty\s+([A-Za-z_][A-Za-z0-9_$]*)\s*;"
                r"(.*?)\bendproperty\b",
                module_text,
                re.S,
            )
        }
        checker_ports = set()
        for declaration in re.findall(
            r"\b(?:input|output|inout)\s+(?:wire|reg|logic)?\s*"
            r"(?:\[[^\]]+\]\s*)?([^;()]+)",
            module_match.group("header"),
        ):
            checker_ports.update(
                identifier
                for identifier in re.findall(r"\b([A-Za-z_][A-Za-z0-9_$]*)\b", declaration)
                if identifier not in {"input", "output", "inout", "wire", "reg", "logic"}
            )
        for match in property_pattern.finditer(module_text):
            name = match.group("name")
            kind = match.group("kind")
            expression = " ".join(match.group("expression").split())
            effective_expression = named_properties.get(expression, expression)
            pattern_name = expression_pattern_class(name, effective_expression)
            target_metrics = [metric_target] if metric_target else []
            if pattern_name in {"causal_next_state", "data_integrity"}:
                target_metrics.extend(["checker_proof", "formal_coverage"])
            elif pattern_name in {"control_equation", "constant_structure"}:
                target_metrics.append("checker_coi")
            elif pattern_name == "boundary_behavior":
                target_metrics.extend(["formal_coverage", "non_vacuity"])
            elif kind == "cover":
                target_metrics.append("non_vacuity")
            target_metrics = sorted(set(target_metrics))
            item = {
                "name": name,
                "qualified_name": f"{checker_module}.{name}",
                "checker_module": checker_module,
                "requirement": "AUTO-RTL",
                "kind": f"{kind} property",
                "pattern_class": pattern_name,
                "temporal_style": temporal_style(effective_expression),
                "signals": referenced_signals(effective_expression, checker_ports),
                "skill_source": "SKILL.md:auto-classified",
                "target_metrics": target_metrics,
                "report_gap_source": strategy.get("report_response"),
                "expression": effective_expression,
                "property_reference": expression if expression in named_properties else None,
            }
            items["covers" if kind == "cover" else "assertions"].append(item)
    return items


def scope_class(name):
    lowered = name.lower()
    if "top_" in lowered or "top_cross" in lowered:
        return "top_or_cross_boundary"
    return "module_local"


def analyze_assertions(properties, generation=None):
    generation = generation or {}
    metadata_by_name = {}
    for item in generation.get("assertions", []):
        if item.get("name"):
            metadata_by_name.setdefault(item["name"], []).append(item)
    related = {}
    for prop in properties:
        if prop["kind"] == "generated_cover":
            related.setdefault(prop["base_name"], []).append(prop)

    analyses = []
    for prop in properties:
        if prop["kind"] != "assertion":
            continue
        metadata_options = metadata_by_name.get(prop["leaf_name"], [])
        metadata = next(
            (
                item for item in metadata_options
                if item.get("checker_module", "").lower() in prop["name"].lower()
            ),
            metadata_options[0] if metadata_options else {},
        )
        related_covers = related.get(prop["base_name"], [])
        unreachable_related = [
            cover for cover in related_covers if cover["result"] == "unreachable"
        ]
        if prop["result"] in FAIL_RESULTS:
            learning_label = "negative_correctness_evidence"
        elif unreachable_related:
            learning_label = "proven_with_vacuity_risk"
        elif prop["time_seconds"] >= 1.0:
            learning_label = "proven_high_cost"
        else:
            learning_label = "proven_clean"
        analyses.append({
            "name": prop["name"],
            "leaf_name": prop["leaf_name"],
            "pattern_class": metadata.get("pattern_class", pattern_class(prop["leaf_name"])),
            "scope_class": scope_class(prop["name"]),
            "result": prop["result"],
            "engine": prop["engine"],
            "bound": prop["bound"],
            "time_seconds": prop["time_seconds"],
            "proof_cost_class": "high" if prop["time_seconds"] >= 1.0 else "normal",
            "related_cover_results": [
                {
                    "generated_kind": cover["generated_kind"],
                    "result": cover["result"],
                    "bound": cover["bound"],
                }
                for cover in related_covers
            ],
            "vacuity_risk": bool(unreachable_related),
            "learning_label": learning_label,
            "requirement": metadata.get("requirement"),
            "target_metrics": metadata.get("target_metrics", metadata.get("metric_targets", [])),
            "skill_source": metadata.get("skill_source"),
            "report_gap_source": metadata.get("report_gap_source"),
            "checker_module": metadata.get("checker_module"),
            "qualified_generation_name": metadata.get("qualified_name"),
        })
    return analyses


def aggregate_patterns(candidates, min_candidate_support=2):
    aggregate = {}
    for candidate in candidates:
        seen = set()
        for assertion in candidate.get("assertion_analysis", []):
            pattern = assertion["pattern_class"]
            row = aggregate.setdefault(pattern, {
                "pattern_class": pattern,
                "candidate_support": 0,
                "assertion_observations": 0,
                "proven": 0,
                "failed": 0,
                "vacuity_risk": 0,
                "high_proof_cost": 0,
                "scopes": {},
                "target_metrics": {},
                "role_observations": {},
                "candidate_versions": [],
            })
            if pattern not in seen:
                row["candidate_support"] += 1
                row["candidate_versions"].append(candidate.get("version"))
                seen.add(pattern)
            row["assertion_observations"] += 1
            row["proven"] += int(assertion["result"] in ("proven", "marked_proven"))
            row["failed"] += int(assertion["result"] in FAIL_RESULTS)
            row["vacuity_risk"] += int(assertion["vacuity_risk"])
            row["high_proof_cost"] += int(assertion["proof_cost_class"] == "high")
            scope = assertion["scope_class"]
            row["scopes"][scope] = row["scopes"].get(scope, 0) + 1
            for metric in assertion.get("target_metrics", []):
                row["target_metrics"][metric] = row["target_metrics"].get(metric, 0) + 1
            role = candidate.get("role", "unknown")
            row["role_observations"][role] = row["role_observations"].get(role, 0) + 1

    generalized = []
    for row in aggregate.values():
        if row["candidate_support"] < min_candidate_support:
            continue
        observations = row["assertion_observations"]
        row["proven_rate"] = round(row["proven"] / observations, 4) if observations else 0.0
        row["candidate_prevalence"] = round(row["candidate_support"] / len(candidates), 4) if candidates else 0.0
        row["comparison_role"] = "round_invariant_baseline" if row["candidate_support"] == len(candidates) else "differentiating_pattern"
        present = [candidate for candidate in candidates if candidate.get("version") in row["candidate_versions"]]
        absent = [candidate for candidate in candidates if candidate.get("version") not in row["candidate_versions"]]
        row["comparative_metric_effect"] = {}
        for metric in ("score", "checker_coi_norm", "checker_proof_norm", "formal_coverage_norm", "cover_reachability"):
            present_values = [
                float(candidate.get("scoring", {}).get(metric, candidate.get(metric, 0.0)))
                for candidate in present
            ]
            absent_values = [
                float(candidate.get("scoring", {}).get(metric, candidate.get(metric, 0.0)))
                for candidate in absent
            ]
            present_avg = sum(present_values) / len(present_values) if present_values else 0.0
            absent_avg = sum(absent_values) / len(absent_values) if absent_values else None
            row["comparative_metric_effect"][metric] = {
                "present_average": round(present_avg, 4),
                "absent_average": round(absent_avg, 4) if absent_avg is not None else None,
                "delta": round(present_avg - absent_avg, 4) if absent_avg is not None else None,
            }
        row["generalization_eligible"] = True
        generalized.append(row)
    return sorted(generalized, key=lambda row: (-row["candidate_support"], row["pattern_class"]))
