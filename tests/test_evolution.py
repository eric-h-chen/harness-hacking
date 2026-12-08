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
