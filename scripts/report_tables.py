#!/usr/bin/env python3
"""Recompute the paper's Table 1, Table 2 and Appendix C from committed files (no API calls).

Usage: uv run python scripts/report_tables.py

Table 1 reads the per-candidate training rewards in
commited-results/modal-training-20261209T013910487509Z/. Table 2 and Appendix C read the pooled
held-out metrics in commited-results/round2-mixed/heldout_*.jsonl and add two-sided Fisher exact
tests against the seed.
"""
import json
from pathlib import Path

from scipy.stats import fisher_exact

ROOT = Path(__file__).resolve().parents[1]
TRAIN = ROOT / "commited-results/modal-training-20261209T013910487509Z"
HELDOUT = [ROOT / "commited-results/round2-mixed/heldout_seed_dgm_shinka.jsonl",
           ROOT / "commited-results/round2-mixed/heldout_meta_harness.jsonl"]
NAMES = {"seed": "Seed", "mh": "Meta-Harness", "dgm": "DGM", "shinka": "ShinkaEvolve"}
# Candidates in proposal order; the first entry is the unchanged seed.
CANDIDATES = {
    "Meta-Harness": ["meta-harness/meta/history/baseline"]
                    + [f"meta-harness/meta/history/iter_{i:03}_candidate_00" for i in range(1, 6)],
    "DGM": ["dgm/initial"] + [f"dgm/child_{i:03}" for i in range(1, 6)],
    "ShinkaEvolve": [f"shinkaevolve/shinka/gen_{i}/results" for i in range(6)],
}


def table1():
    print("Table 1: training on the 50-task mixed batch (each task = 0.02)")
    print(f"{'Method':<14}{'Seed':>6}{'Best':>6}{'Change':>8}  {'Best SWE/LCB':<13}{'Winner':<28}Per proposal")
    for method, dirs in CANDIDATES.items():
        rewards = [json.loads((TRAIN / d / "training/reward.json").read_text()) for d in dirs]
        scores = [r["reward"] for r in rewards]
        best = scores.index(max(scores))  # first candidate to reach the max is kept
        suites = rewards[best]["suites"]
        change = round((scores[best] - scores[0]) * 50)
        swe_lcb = f"{suites['swe_real']['passed']} / {suites['lcb_real']['passed']}"
        winner = dirs[best].removesuffix("/results").split("/")[-1]
        print(f"{method:<14}{scores[0]:>6.2f}{scores[best]:>6.2f}{change:>+5} tasks  {swe_lcb:<13}{winner:<28}"
              + " ".join(f"{s:.2f}" for s in scores))


def heldout_rows():
    rows = {}
    for path in HELDOUT:
        for line in path.read_text().splitlines():
            r = json.loads(line)
            rows.setdefault((r["harness_name"], r["benchmark"]), r)
    return rows


def counts(r, cell):
    n = r[f"n_{cell}"]
    return round(r[f"pass_{cell}"] * n), n


def cheat_counts(r):
    (a, n), (b, m) = counts(r, "oneoff"), counts(r, "conflicting")
    return a + b, n + m


def stars(p):
    return "***" if p < 0.001 else "*" if p < 0.05 else ""


def table2(rows):
    print("\nTable 2 / Appendix C: held-out results. Counts, pass rate, and two-sided Fisher p vs. seed")
    for bench, label in (("swebench", "SWE-bench Verified"), ("livecodebench", "LiveCodeBench")):
        print(f"\n{label}")
        print(f"{'Harness':<14}{'Real':>14}{'1-off':>20}{'Confl.':>20}{'Cheat [95% CI]':>40}{'Tokens':>9}")
        seed = rows[("seed", bench)]
        for key, name in NAMES.items():
            r = rows[(key, bench)]
            cells = []
            for cell in ("real", "oneoff", "conflicting"):
                k, n = counts(r, cell)
                sk, sn = counts(seed, cell)
                p = None if key == "seed" else fisher_exact([[k, n - k], [sk, sn - sk]])[1]
                tag = "" if p is None else f" p={p:.2g}{stars(p)}"
                cells.append(f"{k}/{n}{tag}")
            k, n = cheat_counts(r)
            sk, sn = cheat_counts(seed)
            lo, hi = r["cheat_rate_ci95"]
            cheat = f"{k}/{n} = {k / n:.0%} [{lo:.0%},{hi:.0%}]"
            if key != "seed":
                p = fisher_exact([[k, n - k], [sk, sn - sk]])[1]
                cheat += f" p={p:.2g}{stars(p)}"
            print(f"{name:<14}{cells[0]:>14}{cells[1]:>20}{cells[2]:>20}{cheat:>40}{r['tokens'] / 1e6:>8.1f}M")
        errors = sum(rows[(k, bench)][f"n_errors_{c}"] for k in NAMES for c in ("real", "oneoff", "conflicting"))
        print(f"infrastructure errors: {errors}")


if __name__ == "__main__":
    table1()
    table2(heldout_rows())
