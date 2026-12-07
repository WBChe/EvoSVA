#!/usr/bin/env python3
"""Evaluate final promoted assertions on NICE using the OpenSSH host alias nice."""
import argparse
import csv
import hashlib
import json
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FLOW = ROOT / 'sva_flow'
MUTANTS = ROOT / 'benchmarks_mutant'
OUT = MUTANTS / 'nice_results'
sys.path.insert(0, str(FLOW / 'scripts'))
from fpv_results import parse_property_results
from run_nice import reset_command


def read_json(path):
    return json.loads(path.read_text())


def save(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
    tmp.replace(path)


def inventory():
    config = read_json(FLOW / 'design_all.json')
    for directory in sorted({p.parent for p in MUTANTS.glob('[A-Z]*/*/M_*') if p.is_dir()}):
        case = directory.name
        cfg = config[case]
        version = read_json(FLOW / 'history' / f'{case}.history.json')['best_version']
        mutants = sorted(directory.glob('M_*'))
        canonical = {Path(x).name: (FLOW / x).resolve() for x in cfg['rtl_files']}
        control = canonical.copy()
        # Files shared by every snapshot can differ from the training revision.
        # Keep those files identical on both sides of the comparison.
        varying = []
        for name in sorted({p.name for m in mutants for p in m.iterdir() if p.is_file()}):
            files = [m / name for m in mutants]
            contents = {f.read_bytes() if f.exists() else None for f in files}
            if len(contents) > 1:
                varying.append(name)
            elif name in control:
                control[name] = files[0]
        baseline = ROOT / 'benchmarks' / directory.parent.name / case
        yield case, version, cfg, 'original', '', control
        for m in mutants:
            changed = [n for n in varying if (m/n).is_file() and
                       (not (baseline/n).is_file() or (m/n).read_bytes() != (baseline/n).read_bytes())]
            if len(changed) != 1:
                raise ValueError(f'{m}: ambiguous target files {changed}')
            target = changed[0]
            files = {name: (m/name if (m/name).is_file() else path) for name, path in control.items()}
            if case == 'versatile_fifo' and target == 'async_fifo_dw_simplex_top.v':
                files[target] = m/target
            yield case, version, cfg, m.name, target, files


def stage(job, wd, seconds):
    case, version, cfg, _, _, files = job
    sources = dict(files)
    replacement = None
    if case == 'versatile_fifo' and 'async_fifo_dw_simplex_top.v' in sources:
        top_file = sources.pop('async_fifo_dw_simplex_top.v')
        combined = sources['async_fifo_dw_simplex_actel.v'].read_bytes()
        pattern = rb'(?ms)^module\s+async_fifo_dw_simplex_top\b.*?\bendmodule\b'
        matches = list(re.finditer(pattern, combined))
        golden = (ROOT/'benchmarks/MEMORY_CORE/versatile_fifo/async_fifo_dw_simplex_top.v').read_bytes()
        def normalize(data):
            data = re.sub(rb'/\*.*?\*/|//[^\n]*', b'', data, flags=re.S)
            return re.sub(rb'\s+', b'', data)
        if len(matches) != 1 or normalize(matches[0][0]) != normalize(golden):
            raise ValueError('FIFO embedded top differs from the standalone baseline')
        mutated = top_file.read_bytes()
        if len(re.findall(rb'\bmodule\s+async_fifo_dw_simplex_top\b', mutated)) != 1:
            raise ValueError('Expected one mutant FIFO top module')
        replacement = re.sub(pattern, lambda match: mutated, combined, count=1)
    for kind, suffix in [('sva', 'sva'), ('bind', 'bind.sv')]:
        path = FLOW/kind/f'{case}.{version}.{suffix}'
        sources[path.name] = path
    for name, src in sources.items():
        data = src.read_bytes()
        if replacement is not None and name == 'async_fifo_dw_simplex_actel.v':
            data = replacement
        if name == 'inc.v' and b'`default_nettype none' in data and b'`default_nettype wire' not in data:
            data += b'\n`default_nettype wire\n'
        if case == 'aes_cipher' and name.endswith('.bind.sv'):
            # Snapshot port rst is active low, named rst_n in the training RTL.
            data = re.sub(rb'(\.rst_n\s*\()rst_n\)', rb'\g<1>rst)', data)
            cfg = dict(cfg, reset='rst')
        (wd/name).write_bytes(data)
    (wd/'design.f').write_text('+incdir+.\n' + '\n'.join(sources) + '\n')
    (wd/'fpv.tcl').write_text(
        f"clear -all\nanalyze -sv -f design.f\nelaborate -top {cfg['top']}\n"
        f"clock {cfg['clock']}\n{reset_command(cfg)}\nprove -all -time_limit {seconds}s\n"
        "report -summary -force -result -file fpv.rpt\nexit\n")
    digest = hashlib.sha256()
    for p in sorted(wd.iterdir()):
        digest.update(p.name.encode() + b'\0' + hashlib.sha256(p.read_bytes()).digest())
    return digest.hexdigest()


def assertions(report):
    text = report.read_text(errors='replace')
    total = re.search(r'^\s*assertions\s*:\s*(\d+)', text, re.M)
    props = {p['name']: p['result'] for p in parse_property_results(report) if p['kind'] == 'assertion'}
    if not total or not props or len(props) != int(total[1]):
        raise ValueError('incomplete JasperGold assertion table')
    return props


def read_baseline(job):
    case, version, _, _, _, _ = job
    dest = OUT/case/'original'
    try:
        state = read_json(dest/'job.json')
        if state.get('version') != version:
            return {'status': 'baseline_version_mismatch'}
        if state['status'] != 'ok':
            return {'status': state['status']}
        # Validate the archived input signature with the original proof budget.
        log = (dest/'jasper.log').read_text(errors='replace')
        limit = re.search(r'% prove -all -time_limit (\d+)s', log)
        with tempfile.TemporaryDirectory() as tmp:
            if not limit or stage(job, Path(tmp), int(limit[1])) != state.get('signature'):
                return {'status': 'baseline_input_mismatch'}
        return {'status': 'ok', 'properties': assertions(dest/'fpv.rpt')}
    except FileNotFoundError:
        return {'status': 'missing_baseline'}
    except (ValueError, KeyError):
        return {'status': 'invalid_baseline'}


def evaluate(job, sock, args):
    case, version, _, variant, target, files = job
    result = dict(case=case, version=version, variant=variant, target=target)
    dest = OUT/case/variant
    dest.mkdir(parents=True, exist_ok=True)
    state = dest/'job.json'
    if target and target not in files:
        result.update(status='outside_filelist')
        save(state, result)
        return result
    ssh = ['ssh', '-S', sock, '-o', 'BatchMode=yes', 'nice']
    with tempfile.TemporaryDirectory() as work:
        wd = Path(work)
        signature = stage(job, wd, args.prove_seconds)
        result.update(signature=signature)
        report = dest/'fpv.rpt'
        if not args.rerun and state.exists() and report.exists():
            old = read_json(state)
            if old.get('signature') == signature and old.get('status') == 'ok':
                result.update(status='ok', properties=assertions(report))
                return result
        result.update(status='running')
        save(state, result)
        if report.exists():
            report.unlink()
        remote = subprocess.check_output(ssh + ['mktemp -d "$HOME/evosva-mutant.XXXXXXXX"'], text=True).strip()
        if not re.fullmatch(r'/[\w./-]+/evosva-mutant\.[\w]+', remote):
            raise RuntimeError(f'unexpected remote scratch path {remote!r}')
        result['remote'] = remote
        q = shlex.quote(remote)
        with tempfile.TemporaryFile() as bundle:
            with tarfile.open(fileobj=bundle, mode='w:gz') as tar:
                for src in wd.iterdir():
                    tar.add(src, arcname=src.name)
            bundle.seek(0)
            subprocess.run(ssh + [f'tar -xzf - -C {q}'], stdin=bundle, check=True)
        cmd = f'cd {q} && module load lic jasper && timeout -k 30s {args.job_seconds}s jg -no_gui fpv.tcl'
        with (dest/'jasper.log').open('wb') as log:
            rc = subprocess.run(ssh + ['bash -lc ' + shlex.quote(cmd)], stdout=log, stderr=subprocess.STDOUT).returncode
        if rc == 255:
            raise RuntimeError(f'SSH connection interrupted; remote work directory {remote}')
        if rc:
            result.update(status='timeout' if rc in (124, 137) else 'jasper_error', returncode=rc)
        else:
            with (wd/'download').open('wb') as out:
                got = subprocess.run(ssh + [f'cat {q}/fpv.rpt'], stdout=out).returncode
            if got == 255:
                raise RuntimeError('SSH interrupted while downloading report')
            report.write_bytes((wd/'download').read_bytes())
            try:
                result.update(status='ok', properties=assertions(report))
            except ValueError as exc:
                result.update(status='invalid_report', reason=str(exc))
        save(state, result)
        if result['status'] == 'ok':
            subprocess.run(ssh + [f'rm -rf -- {q}'], check=True)
        return result


def compare(base, mutant):
    if mutant['status'] == 'outside_filelist':
        return 'outside_filelist', []
    if base['status'] != 'ok' or mutant['status'] != 'ok':
        return 'inconclusive', []
    orig, mut = base['properties'], mutant['properties']
    hits = sorted(p for p in orig if orig[p] == 'proven' and mut.get(p) in {'cex','ar_cex'})
    if hits:
        return 'detected', hits
    if orig.keys() == mut.keys() and all(v == 'proven' for v in mut.values()):
        return 'not_detected', []
    return 'inconclusive', []


def table(name, fields, rows):
    path = OUT/name
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def summarize(jobs, done):
    rows, counts = [], {}
    for case, version, _, variant, target, _ in jobs:
        if variant == 'original':
            continue
        base = done.get((case,'original'), {'status':'pending'})
        mut = done.get((case,variant), {'status':'pending'})
        status, hits = ('pending', []) if mut['status'] == 'pending' else compare(base, mut)
        rows.append(dict(case=case, version=version, mutant=variant, target=target, result=status,
                         baseline_status=base['status'], mutant_status=mut['status'],
                         detected_assertions='|'.join(hits)))
        counts.setdefault(case, Counter())[status] += 1
    table('mutants.csv', rows[0].keys(), rows)
    counts['TOTAL'] = sum(counts.values(), Counter())
    summary = []
    for case, c in counts.items():
        total = sum(c.values())
        summary.append(dict(case=case, total=total, **{s:c[s] for s in
                       ['detected','not_detected','inconclusive','outside_filelist','pending']},
                       detected_over_total=f"{c['detected']/total:.2%}"))
    table('summary.csv', summary[0].keys(), summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prove-seconds', type=int, default=1800)
    parser.add_argument('--job-seconds', type=int, default=1800)
    parser.add_argument('--rerun', action='store_true', help='ignore cached successful reports')
    args = parser.parse_args()
    if min(args.prove_seconds, args.job_seconds) <= 0:
        parser.error('timeouts must be positive')
    jobs = []
    done = {}
    for job in inventory():
        case, _, _, variant, _, _ = job
        if variant == 'original':
            done[case, variant] = read_baseline(job)
        else:
            jobs.append(job)
    if not jobs:
        parser.error('no mutant directories found')
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='evosva-ssh-', dir='/tmp') as tmp:
        sock = str(Path(tmp)/'mux')
        subprocess.run(['ssh','-M','-S',sock,'-fN','-o','ServerAliveInterval=30','nice'], check=True)
        try:
            subprocess.run(['ssh','-S',sock,'nice', "bash -lc 'module load lic jasper && command -v jg && command -v timeout'"], check=True)
            for i, job in enumerate(jobs, 1):
                case, ver, _, variant, _, _ = job
                print(f'[{i}/{len(jobs)}] {case} {ver} {variant}', flush=True)
                done[case,variant] = evaluate(job, sock, args)
                summarize(jobs, done)
        finally:
            subprocess.run(['ssh','-S',sock,'-O','exit','nice'], check=False)
    print(OUT/'summary.csv')


if __name__ == '__main__':
    main()
