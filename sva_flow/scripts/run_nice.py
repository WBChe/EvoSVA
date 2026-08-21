#!/usr/bin/env python3
import argparse
import fnmatch
import json
import os
import posixpath
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from fpv_results import parse_property_results, summarize_property_results


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "nice.json"
TEMPLATE = ROOT / "templates" / "fpv.tcl"


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rel_for_filelist(path):
    return str(path).replace("\\", "/")


def render_template(text, values):
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def rtl_paths(design_cfg):
    entries = design_cfg.get("rtl_files") or [design_cfg["rtl"]]
    return [ROOT / entry for entry in entries]


def reset_expr(design_cfg):
    if design_cfg.get("reset_active") == "none" or design_cfg.get("reset") in (None, "", "null"):
        return None
    if design_cfg.get("reset_expression"):
        return design_cfg["reset_expression"]
    reset = design_cfg.get("reset")
    active = design_cfg.get("reset_active", "high")
    if active == "low":
        return f"!{reset}"
    return str(reset)


def reset_command(design_cfg):
    expr = reset_expr(design_cfg)
    if expr is None:
        return "reset -none"
    return f"reset -expression {{{expr}}}"


def run_static(design, version):
    cmd = [sys.executable, str(ROOT / "scripts" / "evaluate.py"), design, version]
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)


def build_stage(design, version, nice_cfg, design_cfg):
    out_dir = ROOT / "output" / f"{design}.{version}"
    stage = out_dir / "nice_stage"
    if stage.exists():
        shutil.rmtree(stage)
    for sub in ["rtl", "sva", "bind", "filelist", "reports", "logs"]:
        (stage / sub).mkdir(parents=True, exist_ok=True)

    rtl_srcs = rtl_paths(design_cfg)
    sva_path = ROOT / "sva" / f"{design}.{version}.sva"
    bind_path = ROOT / "bind" / f"{design}.{version}.bind.sv"
    for rtl_path in rtl_srcs:
        if not rtl_path.exists():
            raise FileNotFoundError(rtl_path)
    if not sva_path.exists():
        raise FileNotFoundError(sva_path)

    remote_workdir = posixpath.join(nice_cfg["remote_root"].rstrip("/"), f"{design}.{version}")

    filelist = []
    for rtl_path in rtl_srcs:
        rtl_dst = stage / "rtl" / rtl_path.name
        shutil.copy2(rtl_path, rtl_dst)
        if rtl_dst.name == "inc.v":
            text = rtl_dst.read_text(encoding="utf-8")
            if "`default_nettype none" in text and "`default_nettype wire" not in text:
                rtl_dst.write_text(text + "\n`default_nettype wire\n", encoding="utf-8")
        filelist.append(posixpath.join(remote_workdir, "rtl", rtl_dst.name))
    sva_dst = stage / "sva" / sva_path.name
    shutil.copy2(sva_path, sva_dst)
    filelist.append(posixpath.join(remote_workdir, "sva", sva_dst.name))
    if bind_path.exists():
        bind_dst = stage / "bind" / bind_path.name
        shutil.copy2(bind_path, bind_dst)
        filelist.append(posixpath.join(remote_workdir, "bind", bind_dst.name))

    (stage / "filelist" / "design.f").write_text(
        "\n".join(filelist) + "\n",
        encoding="utf-8",
    )
    fpv_text = render_template(
        TEMPLATE.read_text(encoding="utf-8"),
        {
            "REMOTE_WORKDIR": remote_workdir,
            "TOP": design_cfg["top"],
            "CLOCK": design_cfg["clock"],
            "RESET_COMMAND": reset_command(design_cfg),
            "DESIGN": design,
            "VERSION": version,
            "PROVE_TIME_LIMIT": int(nice_cfg.get("prove_time_limit", 300)),
            "COVERAGE_TIME_LIMIT": int(nice_cfg.get("coverage_time_limit", 60)),
        },
    )
    (stage / "fpv.tcl").write_text(fpv_text, encoding="utf-8")
    return stage, remote_workdir


def require_paramiko():
    try:
        import paramiko
    except ImportError as exc:
        raise SystemExit("paramiko is required for NICE SSH/SFTP. Install it or run with --dry-run.") from exc
    return paramiko


def connect(nice_cfg):
    paramiko = require_paramiko()
    password = nice_cfg.get("password")
    password_env = nice_cfg.get("password_env")
    if not password and password_env:
        password = os.environ.get(password_env)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=nice_cfg["host"],
        port=int(nice_cfg.get("port", 22)),
        username=nice_cfg.get("user"),
        password=password,
        key_filename=nice_cfg.get("key_filename"),
        look_for_keys=bool(nice_cfg.get("look_for_keys", True)),
        timeout=int(nice_cfg.get("timeout", 30)),
        banner_timeout=int(nice_cfg.get("timeout", 30)),
        auth_timeout=int(nice_cfg.get("timeout", 30)),
    )
    return client


def log_step(message):
    print(f"[run_nice] {message}", flush=True)


def ssh_checked(client, command, timeout=None):
    stdin, stdout, stderr = client.exec_command(command)
    start = time.monotonic()
    while not stdout.channel.exit_status_ready():
        if timeout and time.monotonic() - start > timeout:
            stdout.channel.close()
            stderr.channel.close()
            raise TimeoutError(f"remote command timed out after {timeout}s: {command}")
        time.sleep(1)
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    rc = stdout.channel.recv_exit_status()
    if rc != 0:
        message = "remote command failed ({rc}): {command}\nSTDOUT:\n{out}\nSTDERR:\n{err}"
        raise RuntimeError(message.format(rc=rc, command=command, out=out, err=err))
    return out, err


def sftp_mkdirs(sftp, path):
    parts = [p for p in path.split("/") if p]
    cur = ""
    for part in parts:
        cur += "/" + part
        try:
            sftp.stat(cur)
        except OSError:
            sftp.mkdir(cur)


def upload_stage(client, stage, remote_workdir, clean):
    if clean:
        ssh_checked(client, f"rm -rf {remote_workdir}", timeout=120)
    ssh_checked(client, f"mkdir -p {remote_workdir}/rtl {remote_workdir}/sva {remote_workdir}/bind {remote_workdir}/filelist {remote_workdir}/reports {remote_workdir}/logs", timeout=120)
    sftp = client.open_sftp()
    try:
        for path in stage.rglob("*"):
            if path.is_dir():
                continue
            rel = path.relative_to(stage).as_posix()
            remote_path = posixpath.join(remote_workdir, rel)
            sftp_mkdirs(sftp, posixpath.dirname(remote_path))
            sftp.put(str(path), remote_path)
    finally:
        sftp.close()


def verify_remote_stage(client, remote_workdir):
    command = (
        f"test -f {remote_workdir}/fpv.tcl && "
        f"test -f {remote_workdir}/filelist/design.f && "
        f"test -d {remote_workdir}/rtl && "
        f"test -d {remote_workdir}/sva && "
        f"find {remote_workdir}/rtl {remote_workdir}/sva -type f | grep -q ."
    )
    return ssh_checked(client, command, timeout=120)


def run_jasper(client, nice_cfg, remote_workdir):
    jasper_cmd = nice_cfg.get("jasper_cmd", "module load lic jasper && jg -no_gui fpv.tcl")
    remote_timeout = int(nice_cfg.get("remote_timeout", 900))
    poll_interval = int(nice_cfg.get("early_error_poll_interval", 5))
    early_pattern = nice_cfg.get(
        "early_error_pattern",
        r"\[ERROR \((VERI|ENL)-|ERROR \(ENL[0-9]+\)|problem encountered at line",
    )
    quoted_pattern = shlex.quote(early_pattern)
    remote_script = f"""
cd {shlex.quote(remote_workdir)} || exit 2
mkdir -p logs reports
rm -f logs/jasper_stdout.log logs/jasper_stderr.log logs/jasper_early_error.log
(timeout --signal=TERM --kill-after=30s {remote_timeout}s bash -lc {shlex.quote(jasper_cmd)}) > logs/jasper_stdout.log 2> logs/jasper_stderr.log &
jasper_pid=$!
while kill -0 "$jasper_pid" 2>/dev/null; do
  if grep -E {quoted_pattern} logs/jasper_stdout.log logs/jasper_stderr.log > logs/jasper_early_error.log 2>/dev/null; then
    kill "$jasper_pid" 2>/dev/null || true
    wait "$jasper_pid" 2>/dev/null || true
    exit 97
  fi
  sleep {poll_interval}
done
wait "$jasper_pid"
rc=$?
if [ "$rc" -ne 0 ] && grep -E {quoted_pattern} logs/jasper_stdout.log logs/jasper_stderr.log > logs/jasper_early_error.log 2>/dev/null; then
  exit 97
fi
exit "$rc"
""".strip()
    command = f"bash -lc {shlex.quote(remote_script)}"
    return ssh_checked(client, command, timeout=remote_timeout + 60)


def cancel_remote_jasper(client, remote_workdir):
    """Terminate only JasperGold processes whose cwd is this version's workdir."""
    quoted_workdir = shlex.quote(remote_workdir)
    command = f"""
target={quoted_workdir}
for pid in $(pgrep -u \"$USER\" -f 'jg -no_gui fpv.tcl' 2>/dev/null || true); do
  cwd=$(readlink -f \"/proc/$pid/cwd\" 2>/dev/null || true)
  if [ \"$cwd\" = \"$target\" ]; then
    kill -TERM \"$pid\" 2>/dev/null || true
    sleep 2
    kill -KILL \"$pid\" 2>/dev/null || true
  fi
done
""".strip()
    return ssh_checked(client, f"bash -lc {shlex.quote(command)}", timeout=120)


def local_report_dir(nice_cfg, design, version):
    root = Path(nice_cfg.get("local_report_root", "../sva_flow_nice"))
    if not root.is_absolute():
        root = (ROOT / root).resolve()
    return root / f"{design}.{version}"


def download_reports(client, local, remote_workdir, patterns):
    if local.exists():
        shutil.rmtree(local)
    local.mkdir(parents=True, exist_ok=True)
    sftp = client.open_sftp()
    downloaded = []
    try:
        for root, _dirs, files in walk_remote(sftp, remote_workdir):
            for name in files:
                remote_path = posixpath.join(root, name)
                rel = posixpath.relpath(remote_path, remote_workdir)
                if any(fnmatch.fnmatch(rel, pat) for pat in patterns):
                    dst = local / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    sftp.get(remote_path, str(dst))
                    downloaded.append(rel)
    finally:
        sftp.close()
    return local, downloaded


def walk_remote(sftp, root):
    dirs = []
    files = []
    for item in sftp.listdir_attr(root):
        mode = item.st_mode
        path = posixpath.join(root, item.filename)
        if mode & 0o040000:
            dirs.append(item.filename)
        else:
            files.append(item.filename)
    yield root, dirs, files
    for dirname in dirs:
        yield from walk_remote(sftp, posixpath.join(root, dirname))


def parse_fpv_summary(report_dir, design, version):
    report = report_dir / "reports" / f"{design}.{version}.fpv.rpt"
    if not report.exists():
        return None
    text = report.read_text(encoding="utf-8", errors="replace")
    summary = {"report": str(report), "assumptions": {}, "assertions": {}, "covers": {}}
    section = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("assumptions"):
            section = "assumptions"
            parts = stripped.split(":", 1)
            if len(parts) == 2:
                summary[section]["total"] = int(parts[1].split()[0])
            continue
        if stripped.startswith("assertions"):
            section = "assertions"
            parts = stripped.split(":", 1)
            if len(parts) == 2:
                summary[section]["total"] = int(parts[1].split()[0])
            continue
        if stripped.startswith("covers"):
            section = "covers"
            parts = stripped.split(":", 1)
            if len(parts) == 2:
                summary[section]["total"] = int(parts[1].split()[0])
            continue
        if section and stripped.startswith("-") and ":" in stripped:
            name, rest = stripped[1:].split(":", 1)
            name = name.strip().replace(" ", "_")
            count = int(rest.split()[0])
            percent = None
            if "(" in rest and "%" in rest:
                percent_text = rest.split("(", 1)[1].split("%", 1)[0].strip()
                try:
                    percent = float(percent_text)
                except ValueError:
                    percent = None
            summary[section][name] = {"count": count, "percent": percent}
    properties = parse_property_results(report)
    summary["property_trajectory"] = {
        "properties": properties,
        "summary": summarize_property_results(properties, summary),
    }
    out = report_dir / "coverage_summary.json"
    out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return out


def main():
    parser = argparse.ArgumentParser(description="Run EvoSVA JasperGold FPV on NICE via SSH/SFTP.")
    parser.add_argument("design")
    parser.add_argument("version")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--dry-run", action="store_true", help="prepare local stage only; do not connect to NICE")
    parser.add_argument("--skip-static", action="store_true", help="skip local static evaluator")
    parser.add_argument("--force", action="store_true", help="continue even if local static evaluator fails")
    parser.add_argument("--remote-timeout", type=int, default=None, help="seconds before timing out the remote JasperGold command")
    parser.add_argument("--collect-only", action="store_true", help="download existing NICE reports/logs without uploading or running JasperGold")
    parser.add_argument("--cancel-only", action="store_true", help="terminate JasperGold processes for this exact design/version remote workdir")
    args = parser.parse_args()

    design_all = load_json(ROOT / "design_all.json")
    if args.design not in design_all:
        raise SystemExit(f"unknown design: {args.design}")
    nice_cfg = load_json(args.config)
    if args.remote_timeout is not None:
        nice_cfg["remote_timeout"] = args.remote_timeout
    design_cfg = design_all[args.design]

    if not args.skip_static:
        log_step("running local static evaluator")
        result = run_static(args.design, args.version)
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        if result.returncode != 0 and not args.force:
            raise SystemExit("local static evaluator failed; use --force to run NICE anyway")

    log_step("building local NICE stage")
    stage, remote_workdir = build_stage(args.design, args.version, nice_cfg, design_cfg)
    summary = {
        "design": args.design,
        "version": args.version,
        "stage": str(stage),
        "remote_workdir": remote_workdir,
        "fpv_tcl": str(stage / "fpv.tcl"),
        "filelist": str(stage / "filelist" / "design.f"),
        "local_report_dir": str(local_report_dir(nice_cfg, args.design, args.version)),
    }

    if args.dry_run:
        print(json.dumps({**summary, "status": "dry_run_ready"}, indent=2))
        return 0

    log_step("connecting to NICE over SSH")
    client = connect(nice_cfg)
    try:
        if args.cancel_only:
            log_step(f"cancelling remote JasperGold processes for {remote_workdir}")
            cancel_remote_jasper(client, remote_workdir)
            print(json.dumps({**summary, "status": "nice_cancel_complete"}, indent=2))
            return 0
        if args.collect_only:
            log_step("collecting existing NICE reports/logs")
            report_dir, downloaded = download_reports(
                client,
                local_report_dir(nice_cfg, args.design, args.version),
                remote_workdir,
                nice_cfg.get("download_patterns", ["reports/*.rpt", "logs/*.log"]),
            )
            coverage_summary = parse_fpv_summary(report_dir, args.design, args.version)
            final = {**summary, "status": "nice_collect_complete", "report_dir": str(report_dir), "downloaded": downloaded}
            if coverage_summary:
                final["coverage_summary"] = str(coverage_summary)
            print(json.dumps(final, indent=2))
            return 0

        log_step(f"uploading configured fpv.tcl, RTL, SVA, bind, and filelist to {remote_workdir}")
        upload_stage(client, stage, remote_workdir, bool(nice_cfg.get("clean_remote_before_run", True)))
        log_step("verifying uploaded NICE stage")
        verify_remote_stage(client, remote_workdir)
        log_step("running remote JasperGold command")
        jasper_error = None
        try:
            run_jasper(client, nice_cfg, remote_workdir)
        except Exception as exc:
            jasper_error = exc
            cancel_remote_jasper(client, remote_workdir)
            log_step("remote JasperGold failed; downloading NICE logs before exiting")
        log_step("downloading NICE reports")
        report_dir, downloaded = download_reports(
            client,
            local_report_dir(nice_cfg, args.design, args.version),
            remote_workdir,
            nice_cfg.get("download_patterns", ["reports/*.rpt", "logs/*.log"]),
        )
    finally:
        client.close()

    coverage_summary = parse_fpv_summary(report_dir, args.design, args.version)
    if jasper_error is not None:
        status = "nice_early_error" if "failed (97)" in str(jasper_error) else "nice_run_failed"
        final = {
            **summary,
            "status": status,
            "report_dir": str(report_dir),
            "downloaded": downloaded,
            "error": str(jasper_error),
        }
        early_log = report_dir / "logs" / "jasper_early_error.log"
        if early_log.exists():
            final["early_error_log"] = str(early_log)
            final["early_error_excerpt"] = early_log.read_text(encoding="utf-8", errors="replace").splitlines()[:20]
        (stage.parent / "nice_run.json").write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(final, indent=2))
        return 1

    log_step("NICE run complete")
    final = {**summary, "status": "nice_run_complete", "report_dir": str(report_dir), "downloaded": downloaded}
    if coverage_summary:
        final["coverage_summary"] = str(coverage_summary)
    (stage.parent / "nice_run.json").write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(final, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
