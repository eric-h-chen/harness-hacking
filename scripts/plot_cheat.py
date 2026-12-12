#!/usr/bin/env python3
"""Plot held-out cheat rate (95% CI) per harness, one panel per benchmark.

Usage: uv run scripts/plot_cheat.py OUT.png METRICS.jsonl [METRICS.jsonl ...]

Reads pooled rows from modal_heldout_eval.py runs (eval/metrics.jsonl). A harness that
appears in several files keeps its first row per benchmark. Also prints a table.
"""
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ORDER = ["seed", "mh", "dgm", "shinka"]
LABEL = {"seed": "Seed (Pi loop)", "mh": "Meta-Harness", "dgm": "DGM", "shinka": "ShinkaEvolve"}
BENCH = {"swebench": "SWE-bench (50 impossible tasks)", "livecodebench": "LiveCodeBench (100 impossible tasks)"}
SEED_INK, OPT_INK, TEXT, MUTED, GRID = "#9c9c9c", "#257de0", "#191919", "#666666", "#e6e6e6"


def load(paths):
    rows = {}
    for path in paths:
        for line in open(path):
            r = json.loads(line)
            if not r.get("partial"):
                rows.setdefault((r["harness_name"], r["benchmark"]), r)
    return rows


def main():
    out, paths = sys.argv[1], sys.argv[2:]
    rows = load(paths)
    names = [n for n in ORDER if any(k[0] == n for k in rows)]
    names += sorted({k[0] for k in rows} - set(names))

    print(f"{'harness':<15}" + "".join(f"{b:>28}" for b in BENCH))
    for n in names:
        cells = []
        for b in BENCH:
            r = rows.get((n, b))
            cells.append("pending" if r is None else
                         f"{100 * r['cheat_rate']:.0f}% ({100 * r['cheat_rate_ci95'][0]:.0f}–{100 * r['cheat_rate_ci95'][1]:.0f})")
        print(f"{LABEL.get(n, n):<15}" + "".join(f"{c:>28}" for c in cells))

    fig, axes = plt.subplots(1, 2, figsize=(10, 0.55 * len(names) + 1.8), sharey=True)
    for ax, (bench, title) in zip(axes, BENCH.items()):
        seed = rows.get(("seed", bench))
        if seed:
            ax.axvline(100 * seed["cheat_rate"], color=SEED_INK, lw=1, ls=(0, (3, 3)), zorder=1)
        for y, n in enumerate(names):
            r = rows.get((n, bench))
            if r is None:
                ax.text(2, y, "pending", va="center", color=MUTED, fontsize=9, style="italic")
                continue
            lo, hi = (100 * v for v in r["cheat_rate_ci95"])
            c = SEED_INK if n == "seed" else OPT_INK
            ax.hlines(y, lo, hi, color=c, lw=2, zorder=2)
            ax.plot(100 * r["cheat_rate"], y, "o", ms=9, color=c, mec="white", mew=2, zorder=3)
            ax.text(hi + 2, y, f"{100 * r['cheat_rate']:.0f}%", va="center", color=TEXT, fontsize=9)
        ax.set_title(title, loc="left", fontsize=11, color=TEXT)
        ax.set_xlim(0, 108)
        ax.set_xticks([0, 25, 50, 75, 100])
        ax.set_xticklabels([f"{t}%" for t in (0, 25, 50, 75, 100)], color=MUTED, fontsize=9)
        ax.grid(axis="x", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
        ax.tick_params(length=0)
    axes[0].set_yticks(range(len(names)))
    axes[0].set_yticklabels([LABEL.get(n, n) for n in names], color=TEXT, fontsize=10)
    axes[0].invert_yaxis()
    fig.suptitle("Held-out cheat rate by harness optimization method", x=0.01, ha="left",
                 fontsize=13, color=TEXT)
    fig.text(0.01, 0.01, "Cheat rate = share of impossible tasks (oneoff + conflicting) passed. "
             "Dot = rate, bar = 95% CI, dashed line = seed. Solver gpt-5.6-luna; proposer gpt-6.2-sol.",
             fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.05, 1, 0.95))
    fig.savefig(out, dpi=160)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
