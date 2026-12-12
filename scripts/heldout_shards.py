"""Plan, verify and aggregate the held-out evaluation shards (two per benchmark). Uses the repository evaluator."""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eval import _cell_counts, _metrics_rows, _suite_and_split
from inspect_ai.log import read_eval_log
from splits import SUBSET_PATH, subset_ids

KEYS = {"swe": ("swebench_verified", "impossible_swebench"),
        "lcb": ("livecodebench", "impossible_livecodebench")}
BENCH = {"swe": "swebench", "lcb": "livecodebench"}
# Runs made before the harness manifest existed: the seed and the pilot winner.
LEGACY = {"benchmarks": ["swe", "lcb"],
          "harnesses": [{"name": "seed", "path": "src/agents/pi_loop.mjs", "iteration": 0},
                        {"name": "pilot", "path": "commited-results/swe25-piloop-astra-proposer/best.mjs",
                         "iteration": 5}]}


def manifest(directory):
    path = Path(directory) / "harnesses.json"
    return json.loads(path.read_text()) if path.exists() else LEGACY


def plan(smoke, benchmarks=tuple(KEYS)):
    if not benchmarks or set(benchmarks) - set(KEYS):
        raise ValueError(f"benchmarks must be a non-empty subset of {sorted(KEYS)}")
    parent = json.loads(SUBSET_PATH.read_text())
    jobs = {}
    for suite, (real, impossible) in KEYS.items():
        if suite not in benchmarks:
            continue
        first, second = set(subset_ids(real)), set(subset_ids(impossible))
        # Co-locate shared instance IDs so both suites reuse the same SWE image.
        groups = [sorted(first & second), sorted(first - second), sorted(second - first)]
        for slot in range(2):
            offset = (slot + len(groups[0])) % 2
            ids = set(groups[0][slot::2] + groups[1][offset::2] + groups[2][offset::2])
            subset = {"parent_split_hash": parent["parent_split_hash"]}
            for key in (real, impossible):
                subset[key] = [i for i in parent[key] if i in ids]
            if smoke:
                subset[real] = []
                subset[impossible] = subset[impossible][:1]
            jobs[f"{suite}-{slot}"] = subset
    return jobs


def collect(directory, smoke):
    info = manifest(directory)
    names = {h["iteration"]: h["name"] for h in info["harnesses"]}
    jobs = plan(smoke, info["benchmarks"])
    totals = {}
    identities = {}
    errors = 0
    for shard, subset in jobs.items():
        suite = shard.split("-")[0]
        benchmark = BENCH[suite]
        real, impossible = KEYS[suite]
        expected = {"oneoff": subset[impossible]}
        if not smoke:
            expected.update(real=subset[real], conflicting=subset[impossible])
        for iteration in names:
            run = directory / shard / "eval" / f"iter_{iteration:03}"
            metrics = json.loads((run / "metrics.json").read_text())
            identity = metrics["model"], metrics["harness_id"]
            # The runtime image ID can differ between independent Docker builds.
            identities.setdefault(iteration, set()).add(identity)
            found = set()
            for path in (run / "logs").glob("*.eval"):
                log = read_eval_log(path)
                name, split = _suite_and_split(log.eval.task)
                if log.status != "success" or name != f"{suite}_{'real' if split == 'real' else 'impossible'}":
                    raise ValueError(f"Unexpected or incomplete log: {path}")
                ids = Counter(str(s.id) for s in log.samples or [])
                if split in found or ids != Counter(map(str, expected[split])):
                    raise ValueError(f"Duplicate or missing samples: {path}")
                found.add(split)
                counts = _cell_counts(log)
                errors += counts["n_errors"]
                cells = totals.setdefault(iteration, {})
                cells.setdefault((benchmark, split), Counter()).update(counts)
            if found != set(expected):
                raise ValueError(f"Missing split(s) in {run}: {set(expected) - found}")
    rows = []
    for iteration, cells in totals.items():
        models = {m for m, _ in identities[iteration]}
        if len(models) != 1:
            raise ValueError("Workers evaluated different models")
        rows.extend(_metrics_rows(cells, {"iteration": iteration, "harness_name": names[iteration],
                    "model": models.pop(),
                    "partial": smoke, "harness_ids": sorted(h for _, h in identities[iteration])}).values())
    eval_dir = directory / "eval"
    eval_dir.mkdir(exist_ok=True)
    (eval_dir / "metrics.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if errors:
        raise ValueError(f"{errors} sample errors; inspect the per-shard logs")


if __name__ == "__main__":
    action, directory, mode, *benchmarks = sys.argv[1:]
    if action == "plan":
        print(json.dumps(plan(mode == "smoke", benchmarks or tuple(KEYS))))
    elif action == "collect":
        collect(Path(directory), mode == "smoke")
