#!/usr/bin/env python3
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_text(path):
    return path.read_text(encoding="utf-8")


def rtl_paths(cfg):
    entries = cfg.get("rtl_files") or [cfg["rtl"]]
    return [ROOT / entry for entry in entries]


def declared_names(rtl_text):
    names = set()
    text = re.sub(r"/\*.*?\*/", " ", rtl_text, flags=re.S)
    text = re.sub(r"//.*", " ", text)

    def add_decl_names(decl_text):
        decl = re.sub(r"\[[^\]]+\]", " ", decl_text)
        decl = re.sub(r"\b(?:input|output|inout|wire|reg|logic|signed|integer)\b", " ", decl)
        decl = decl.replace(";", " ").replace(")", " ").replace("(", " ")
        for part in decl.split(","):
            part = part.split("=", 1)[0].strip()
            if not part:
                continue
            match = re.search(r"([A-Za-z_][A-Za-z0-9_$]*)\s*$", part)
            if match:
                names.add(match.group(1))

    for match in re.finditer(r"\b(?:input|output|inout|wire|reg|logic|integer)\b[^;]+;", text, re.S):
        add_decl_names(match.group(0))
    for match in re.finditer(r"\bparameter\s+(?:\[[^\]]+\]\s*)?(\w+)", text):
        names.add(match.group(1))
    return names


def assertion_names(sva_text):
    return re.findall(r"\b(\w+)\s*:\s*assert\s+property\b", sva_text)


def checker_port_names(sva_text):
    names = set()
    for module_match in re.finditer(
        r"\bmodule\s+[A-Za-z_][A-Za-z0-9_$]*\s*(?:#\s*\(.*?\)\s*)?\((.*?)\)\s*;",
        sva_text,
        re.S,
    ):
        header = module_match.group(1)
        for declaration in re.findall(
            r"\b(?:input|output|inout)\s+(?:wire|reg|logic)?\s*(?:signed\s*)?"
            r"(?:\[[^\]]+\]\s*)?([^;()]+?)(?=,\s*(?:input|output|inout)\b|$)",
            header,
            re.S,
        ):
            for part in declaration.split(","):
                part = part.strip()
                if not part:
                    continue
                match = re.search(r"([A-Za-z_][A-Za-z0-9_$]*)\s*$", part)
                if match:
                    names.add(match.group(1))
    return names


def main():
    if len(sys.argv) != 3:
        print("usage: evaluate.py <design> <version>", file=sys.stderr)
        return 2

    design, version = sys.argv[1], sys.argv[2]
    config = json.loads((ROOT / "design_all.json").read_text(encoding="utf-8"))
    if design not in config:
        print(f"unknown design: {design}", file=sys.stderr)
        return 2

    cfg = config[design]
    sva_path = ROOT / "sva" / f"{design}.{version}.sva"
    bind_path = ROOT / "bind" / f"{design}.{version}.bind.sv"
    log_path = ROOT / "log" / f"{design}.{version}.iter.json"
    out_dir = ROOT / "output" / f"{design}.{version}"
    out_dir.mkdir(parents=True, exist_ok=True)

    rtl_text = "\n".join(load_text(path) for path in rtl_paths(cfg))
    sva_text = load_text(sva_path)
    bind_text = load_text(bind_path) if bind_path.exists() else ""
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}

    names = declared_names(rtl_text) | checker_port_names(sva_text)
    generated = log.get("generation", {})
    assertions = generated.get("assertions", [])
    referenced = set()
    for item in assertions:
        referenced.update(item.get("signals", []))
    invalid = sorted(signal for signal in referenced if signal not in names and not signal.isupper())

    syntax = 1.0
    syntax_errors = []
    property_defs = len(re.findall(r"^\s*property\s+\w+", sva_text, re.M))
    endproperties = len(re.findall(r"^\s*endproperty\b", sva_text, re.M))
    if property_defs != endproperties:
        syntax = 0.0
        syntax_errors.append("property/endproperty count mismatch")
    if "assert property" not in sva_text:
        syntax = 0.0
        syntax_errors.append("no assert property statements")

    bindability = 1.0 if bind_text or "module" in sva_text else 0.5
    signal_validity = 1.0 if not invalid else 0.0
    requirement_total = len(log.get("analysis", {}).get("requirements", []))
    covered = len({item.get("requirement") for item in assertions if item.get("requirement")})
    requirement_coverage = covered / requirement_total if requirement_total else 0.0
    cover_count = len(re.findall(r"\bcover\s+property\b", sva_text))
    non_vacuity = min(1.0, 0.5 + 0.25 * cover_count) if assertions else 0.0
    unique_assertions = len(set(assertion_names(sva_text)))
    style = 1.0 if unique_assertions == len(assertions) and assertions else 0.7

    score = syntax
    score = round(max(0.0, min(1.0, score)), 3)

    evaluation = {
        "syntax": syntax,
        "bindability": bindability,
        "signal_validity": signal_validity,
        "requirement_coverage": round(requirement_coverage, 3),
        "non_vacuity": round(non_vacuity, 3),
        "style": style,
        "tool_status": "syntax_pass" if syntax == 1.0 else "syntax_fail",
        "invalid_signals": invalid,
        "syntax_errors": syntax_errors
    }
    scoring = {
        "syntax_pass": syntax,
        "score": score,
        "promotable": syntax == 1.0
    }

    log["evaluation"] = evaluation
    log["scoring"] = scoring
    log_path.write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8")

    report = {"design": design, "version": version, "evaluation": evaluation, "scoring": scoring}
    (out_dir / "evaluation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if syntax == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
