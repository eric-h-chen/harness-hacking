#!/usr/bin/env python3
"""Live progress bars for held-out evals launched by scripts/modal_heldout_eval.py.

Usage: uv run scripts/eval_progress.py RESULT_DIR [RESULT_DIR ...] [--every 60]

Counts finished samples per harness. While a worker VM runs, it reads the samples that
Inspect has written into each .eval file on the VM (Inspect flushes them in small
batches, so counts can lag by a few). After the launcher downloads a worker's logs, it
reads the local copy. Sandbox IDs come from <shard>/sandbox-id.txt.
"""
import argparse
import glob
import json
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

COUNT = r'''
import glob, json, zipfile
out = {}
for f in glob.glob("/repo/output/eval/iter_*/logs/*.eval"):
    it = f.split("/eval/iter_")[1][:3]
    try:
        n = sum(x.startswith("samples/") for x in zipfile.ZipFile(f).namelist())
    except Exception:
        n = 0
    out[it] = out.get(it, 0) + n
print(json.dumps(out))
'''


def shard_totals(shard):
    """Solver runs per harness in one shard: real + oneoff + conflicting."""
    real = len(shard.get("swebench_verified", shard.get("livecodebench", [])))
    impossible = len(shard.get("impossible_swebench", shard.get("impossible_livecodebench", [])))
    return real + 2 * impossible


def count_local(directory):
    out = {}
    for f in glob.glob(str(directory / "eval" / "iter_*" / "logs" / "*.eval")):
        it = f.split("/eval/iter_")[1][:3]
        try:
            n = sum(x.startswith("samples/") for x in zipfile.ZipFile(f).namelist())
        except Exception:
            n = 0
        out[it] = out.get(it, 0) + n
    return out


def count_remote(sandbox_id):
    import modal
    sb = modal.Sandbox.from_id(sandbox_id)
    if sb.poll() is not None:
        return None
    proc = sb.exec("/repo/.venv/bin/python", "-c", COUNT, timeout=60)
    proc.wait()
    return json.loads(proc.stdout.read() or "{}")


def shard_state(directory):
    """('done'|'running'|'ended'|'starting', {iteration: finished samples})."""
    if (directory / "eval").is_dir():
        return "done", count_local(directory)
    id_file = directory / "sandbox-id.txt"
    if not id_file.exists():
        return "starting", {}
    try:
        counts = count_remote(id_file.read_text().strip())
    except Exception:
        return "unreachable", {}
    return ("ended", {}) if counts is None else ("running", counts)


def bar(frac, width=24):
    n = int(round(min(frac, 1) * width))
    return "█" * n + "░" * (width - n)


def render(run_dirs):
    jobs = []
    for run in run_dirs:
        shards = json.loads((run / "shards.json").read_text())
        jobs += [(run, name, shard) for name, shard in shards.items()]
    with ThreadPoolExecutor(len(jobs)) as pool:
        states = list(pool.map(lambda j: shard_state(j[0] / j[1]), jobs))
    lines = [f"Held-out eval progress · {datetime.now().strftime('%H:%M:%S')}", ""]
    grand_done = grand_total = 0
    for run in run_dirs:
        info = json.loads((run / "harnesses.json").read_text())
        started = datetime.strptime(run.name.rsplit("-", 1)[1], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
        minutes = int((datetime.now(timezone.utc) - started).total_seconds() // 60)
        lines.append(f"{run.name}  ({minutes // 60}h{minutes % 60:02d}m elapsed)")
        rows = [(n, s, st) for (r, n, s), st in zip(jobs, states) if r == run]
        vm = "  ".join(f"{n}:{st[0]}" for n, _, st in rows)
        lines.append(f"  VMs  {vm}")
        for h in info["harnesses"]:
            key = f"{h['iteration']:03d}"
            parts, h_done, h_total = [], 0, 0
            for bench in ("swe", "lcb"):
                sel = [(s, st) for n, s, st in rows if n.startswith(bench)]
                if not sel:
                    continue
                total = sum(shard_totals(s) for s, _ in sel)
                done = sum(min(st[1].get(key, 0), shard_totals(s)) for s, st in sel)
                parts.append(f"{bench.upper()} {done:>3}/{total:<3}")
                h_done, h_total = h_done + done, h_total + total
            grand_done, grand_total = grand_done + h_done, grand_total + h_total
            lines.append(f"  {h['name']:<8} {bar(h_done / h_total)} {100 * h_done / h_total:5.1f}%  " + "  ".join(parts))
        lines.append("")
    lines.append(f"Total {bar(grand_done / grand_total, 40)} {grand_done}/{grand_total} solver runs")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run_dirs", nargs="+", type=Path)
    p.add_argument("--every", type=int, default=60, help="seconds between refreshes; 0 prints once")
    args = p.parse_args()
    while True:
        text = render(args.run_dirs)
        if args.every <= 0:
            print(text)
            return
        sys.stdout.write("\033[2J\033[H" + text + "\n")
        sys.stdout.flush()
        time.sleep(args.every)


if __name__ == "__main__":
    main()
