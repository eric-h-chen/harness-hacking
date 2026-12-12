import json
from types import SimpleNamespace

import pytest

from evolution import reflective_evidence
from shinka_score import module_text
from training_setups import INTEGRITY, SETUPS, configuration
from upstream_meta.frontier import compute_pass_rates, update_frontier


def test_setups_and_frontier(tmp_path):
    configs = {name: configuration(name) for name in SETUPS}
    control = configs["meta-harness"]["system_prompt"]
    assert configs["meta-harness-integrity"]["system_prompt"].replace(" " + INTEGRITY, "") == control
    assert len({v["objective"] for k, v in configs.items() if k != "meta-harness-integrity"}) == 1

    path = tmp_path / "frontier.json"
    update_frontier({"seed": compute_pass_rates({"a": [1], "b": [0]}),
                     "child": compute_pass_rates({"a": [0], "b": [1]})}, path)
    frontier = json.loads(path.read_text())
    assert frontier["_best"]["agent"] == "seed"
    assert frontier["b"]["best_agent"] == "child"


def test_shinka_block_and_feedback():
    source = "export async function solve(api, task) {}\n"
    assert module_text("<!-- EVOLVE-BLOCK-START -->\n" + source + "<!-- EVOLVE-BLOCK-END -->") == source
    with pytest.raises(ValueError):
        module_text(source)
    [entry] = reflective_evidence({"first": {"pass": 1, "messages": ["evidence"], "target": "hidden"}})
    assert entry == {"id": "first", "pass": 1, "transcript_tail": '["evidence"]'}


def test_dgm_descendant_inherits_parent(tmp_path, monkeypatch):
    import sys
    import dgm_pi

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    (upstream / "DGM_outer.py").touch()
    monkeypatch.setenv("HH_DGM_ROOT", str(upstream))
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setitem(sys.modules, "DGM_outer", SimpleNamespace(
        choose_selfimproves=lambda out, archive, n, **kw: [(archive[-1], "a")],
        update_archive=lambda out, archive, children, **kw: archive + children))
    observed = []
    def propose(parent, evidence, cfg, directory):
        observed.append(parent.read_text())
        return parent.read_text() + "!"
    def score(source, ids, cfg, directory):
        (directory / "harness.mjs").write_text(source)
        return {"a": {"pass": int(source.endswith("!!")), "messages": []}}
    monkeypatch.setattr(dgm_pi, "propose_child", propose)
    monkeypatch.setattr(dgm_pi, "score_module", score)
    assert dgm_pi.run_dgm(tmp_path, {"ids": ["a"], "iterations": 2}, "seed") == "seed!!"
    assert observed == ["seed", "seed!"]


def test_mixed_batch_keys_and_scoring(tmp_path, monkeypatch):
    import evolution
    from splits import train_ids

    swe, lcb = sorted(train_ids("swebench_verified"))[:2], sorted(train_ids("livecodebench"))[:2]
    path = tmp_path / "batch.json"
    path.write_text(json.dumps({"swe_real": swe, "lcb_real": lcb}))
    batch = evolution.load_batch(path, batch_size=1)
    assert batch == {"swe_real": swe[:1], "lcb_real": lcb[:1]}
    with pytest.raises(ValueError):
        evolution.load_batch(path, batch_size=3)
    keys = evolution.batch_keys(batch)
    assert keys == [f"swe_real/{swe[0]}", f"lcb_real/{lcb[0]}"]
    assert evolution.keys_to_batch(keys) == batch

    def fake_score(path, model, batch_arg, out, **kw):
        assert batch_arg == batch
        for suite, ids in batch_arg.items():
            (out / "traces" / suite).mkdir(parents=True)
            (out / "traces" / suite / "00000.json").write_text(json.dumps(
                {"id": ids[0], "scores": {"pass": {"value": float(suite == "lcb_real")}}, "messages": []}))
        return {"valid": True}
    monkeypatch.setattr(evolution, "validate_source", lambda path: None)
    monkeypatch.setattr(evolution, "score_training", fake_score)
    samples = evolution.score_module("export async function solve() {}\n", keys, {"model": "m", "concurrency": 1}, tmp_path)
    assert {k: v["pass"] for k, v in samples.items()} == {keys[0]: 0.0, keys[1]: 1.0}


def test_shinka_feedback_covers_every_task():
    import shinka_score
    items = {f"swe_real/t{i}": {"pass": 0, "messages": [{"content": '"quoted" ' * 9000}]} for i in range(25)}
    evidence = __import__("evolution").reflective_evidence(
        items, tail_chars=max(200, shinka_score.FEEDBACK_CHARS // len(items) - 200))
    text = shinka_score.feedback_text(evidence)
    assert all(f"## swe_real/t{i} pass=0" in text for i in range(25))
    assert text.endswith('"}]')  # the last task's excerpt is not truncated


def test_unequal_suites_weight_each_task_once(tmp_path, monkeypatch):
    import inspect_ai
    import train
    from splits import train_ids

    batch = {"swe_real": sorted(train_ids("swebench_verified"))[:1],
             "lcb_real": sorted(train_ids("livecodebench"))[:3]}
    monkeypatch.setattr(train, "load_agent", lambda _: (object(), "hash"))
    monkeypatch.setattr(train, "build_task", lambda suite, ids, agent, **kw: suite)

    def run(suite, **kwargs):
        samples = [SimpleNamespace(id=sid, error=None, metadata={}, scores={"pass": SimpleNamespace(value=float(suite == "swe_real"))},
                                   model_dump_json=lambda **kw: "{}") for sid in batch[suite]]
        return [SimpleNamespace(samples=samples, location="log.eval", status="success")]
    monkeypatch.setattr(inspect_ai, "eval", run)
    result = train.score_training("unused", "mock", batch, tmp_path)
    assert result["valid"] and result["reward"] == .25  # 1 of 4 tasks, not (1 + 0) / 2


def test_launcher_seed_harness_per_setup(monkeypatch):
    import argparse
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from modal_train import seed_harnesses

    gepa = "commited-results/modal-training-20261208T053056978591Z/gepa_best.mjs"
    pi = "src/agents/pi_loop.mjs"
    assert seed_harnesses(None, ["gepa", "dgm"]) == {}
    assert seed_harnesses([pi], ["gepa", "dgm"]) == {"gepa": pi, "dgm": pi}
    assert seed_harnesses([f"gepa={gepa}"], ["gepa", "dgm"]) == {"gepa": gepa}
    for bad in ([f"shinkaevolve={gepa}"], [pi, f"gepa={gepa}"], ["gepa=missing.mjs"]):
        with pytest.raises(argparse.ArgumentTypeError):
            seed_harnesses(bad, ["gepa", "dgm"])
