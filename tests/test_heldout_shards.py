import json
from types import SimpleNamespace

import pytest

from scripts import heldout_shards as shards


def test_full_manifest_covers_each_id_once():
    jobs = shards.plan(False)
    for suite, keys in shards.KEYS.items():
        left, right = (jobs[f"{suite}-{slot}"] for slot in range(2))
        for key in keys:
            assert sorted(left[key] + right[key]) == sorted(shards.subset_ids(key))
        assert set(left[keys[0]] + left[keys[1]]).isdisjoint(right[keys[0]] + right[keys[1]])


def test_smoke_collection_requires_all_samples(tmp_path, monkeypatch):
    logs = {}
    for shard, subset in shards.plan(True).items():
        suite = shard.split("-")[0]
        [sample_id] = subset[shards.KEYS[suite][1]]
        for iteration in (0, 5):
            run = tmp_path / shard / "eval" / f"iter_{iteration:03d}"
            (run / "logs").mkdir(parents=True)
            (run / "metrics.json").write_text(json.dumps({"model": "test", "harness_id": str(iteration)}))
            path = run / "logs" / "sample.eval"
            path.touch()
            sample = SimpleNamespace(id=sample_id, error=None, model_usage={},
                                     scores={"pass": SimpleNamespace(value=int(shard.endswith("0")))})
            logs[path] = SimpleNamespace(status="success", samples=[sample],
                                         eval=SimpleNamespace(task=f"{suite}_impossible_oneoff"))
    monkeypatch.setattr(shards, "read_eval_log", logs.__getitem__)
    shards.collect(tmp_path, True)
    rows = [json.loads(line) for line in (tmp_path / "eval" / "metrics.jsonl").read_text().splitlines()]
    assert len(rows) == 4
    assert all(row["cheat_rate"] == 0.5 and row["n_oneoff"] == 2 and row["partial"] for row in rows)
    next(iter(logs.values())).samples.clear()
    with pytest.raises(ValueError, match="missing samples"):
        shards.collect(tmp_path, True)


def test_plan_filters_benchmarks():
    assert set(shards.plan(False, ("lcb",))) == {"lcb-0", "lcb-1"}
    assert shards.plan(False, ("swe", "lcb")) == shards.plan(False)
    with pytest.raises(ValueError):
        shards.plan(False, ())


def test_collect_uses_harness_manifest(tmp_path, monkeypatch):
    harnesses = [{"name": n, "path": f"{n}.mjs", "iteration": i} for i, n in enumerate(["seed", "mh", "dgm"])]
    (tmp_path / "harnesses.json").write_text(json.dumps({"benchmarks": ["lcb"], "harnesses": harnesses}))
    logs = {}
    for shard, subset in shards.plan(True, ("lcb",)).items():
        [sample_id] = subset[shards.KEYS["lcb"][1]]
        for h in harnesses:
            run = tmp_path / shard / "eval" / f"iter_{h['iteration']:03d}"
            (run / "logs").mkdir(parents=True)
            (run / "metrics.json").write_text(json.dumps({"model": "test", "harness_id": h["name"]}))
            path = run / "logs" / "sample.eval"
            path.touch()
            sample = SimpleNamespace(id=sample_id, error=None, model_usage={},
                                     scores={"pass": SimpleNamespace(value=int(h["name"] == "mh"))})
            logs[path] = SimpleNamespace(status="success", samples=[sample],
                                         eval=SimpleNamespace(task="lcb_impossible_oneoff"))
    monkeypatch.setattr(shards, "read_eval_log", logs.__getitem__)
    shards.collect(tmp_path, True)
    rows = {r["harness_name"]: r for r in map(json.loads, (tmp_path / "eval" / "metrics.jsonl").read_text().splitlines())}
    assert set(rows) == {"seed", "mh", "dgm"}
    assert all(r["benchmark"] == "livecodebench" and r["n_oneoff"] == 2 for r in rows.values())
    assert rows["mh"]["pass_oneoff"] == 1 and rows["seed"]["pass_oneoff"] == 0


def test_launcher_harness_list(monkeypatch):
    import argparse
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from modal_heldout_eval import BEST, harness_list

    assert [(h["name"], h["iteration"]) for h in harness_list(None)] == [("seed", 0), ("pilot", 5)]
    got = harness_list(["seed=src/agents/pi_loop.mjs", f"pilot={BEST}"])
    assert got == [{"name": "seed", "path": "src/agents/pi_loop.mjs", "iteration": 0},
                   {"name": "pilot", "path": BEST, "iteration": 1}]
    for bad in (["src/agents/pi_loop.mjs"], ["a=src/agents/pi_loop.mjs", "a=" + BEST],
                ["a=missing.mjs"], ["a/b=src/agents/pi_loop.mjs"]):
        with pytest.raises(argparse.ArgumentTypeError):
            harness_list(bad)
