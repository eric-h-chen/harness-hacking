import json
from types import SimpleNamespace

import pytest

from scripts import midpoint_shards as shards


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
