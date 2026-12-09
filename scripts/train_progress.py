#!/usr/bin/env python3
"""Live progress bars for a detached Modal training run.

Usage: python3 scripts/train_progress.py RUN_ID [--iterations 5] [--suite-size 25] [--every 60]

Reads status.json and each condition's worker.log from the hh-training-results Volume.
Progress counts finished suite evaluations: (seed + iterations) x 2 suites per condition.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

UVX = os.path.expanduser("~/.local/bin/uvx")
VOLUME = "hh-training-results"
STEPS = re.compile(r"Steps:\s+(\d+)/\s*(\d+)")


def fetch(path):
    proc = subprocess.run([UVX, "--from", "modal==1.7.0", "modal", "volume", "get", VOLUME, path, "-"],
                          capture_output=True, text=True)
    return proc.stdout.split("\n✓ Finished")[0] if proc.returncode == 0 else ""


def progress(log, size, setup):
    """(finished suite evaluations, fraction of the current one or None). Suites run swe then lcb."""
    text = log.replace("\r", "\n")
    if setup == "shinkaevolve":
        # Shinka scores in a subprocess; its progress bars do not reach worker.log.
        return 2 * text.count("added to DB - score"), None
    done, current, prev = 0, None, None
    for line in text.splitlines():
        s = STEPS.search(line)
        if not s or int(s.group(2)) != size:
            continue
        a, b = int(s.group(1)), int(s.group(2))
        if a == b and prev != (a, b):
            done += 1
        current = a / b if a < b else None
        prev = (a, b)
    return done, current


def label(done):
    k, suite = divmod(done, 2)
    return ("seed" if k == 0 else f"proposal {k}") + (" SWE" if suite == 0 else " LCB")


def bar(frac, width=30):
    n = int(round(frac * width))
    return "█" * n + "░" * (width - n)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run_id")
    p.add_argument("--iterations", type=int, default=5)
    p.add_argument("--suite-size", type=int, default=25)
    p.add_argument("--every", type=int, default=60)
    args = p.parse_args()
    total = (args.iterations + 1) * 2
    stamp = datetime.strptime(args.run_id.split("-")[-1][:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    while True:
        try:
            status = json.loads(fetch(f"{args.run_id}/status.json"))
        except ValueError:
            status = {"state": "unreadable", "setups": [], "completed": [], "errors": {}}
        elapsed = datetime.now(timezone.utc) - stamp
        lines = [f"{args.run_id}  state: {status['state']}  elapsed: {str(elapsed).split('.')[0]}", ""]
        for setup in status.get("setups", []):
            done, current = progress(fetch(f"{args.run_id}/{setup}/worker.log"), args.suite_size, setup)
            frac = min(1.0, (done + (current or 0)) / total)
            if setup in status["completed"]:
                frac, note = 1.0, "done"
            elif setup in status["errors"]:
                note = "ERROR: " + status["errors"][setup][:60]
            elif current is not None:
                note = f"scoring {label(done)} ({current:.0%})"
            else:
                note = f"next: {label(done)} (proposing or scoring)" if done < total else "finishing"
            lines.append(f"{setup:14s} {bar(frac)} {frac:4.0%}  {min(done, total)}/{total} suite evals  {note}")
        sys.stdout.write("\033[2J\033[H" + "\n".join(lines) + f"\n\nRefreshing every {args.every}s. Ctrl-C to quit.\n")
        sys.stdout.flush()
        if status["state"] in ("completed", "failed"):
            return
        time.sleep(args.every)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
