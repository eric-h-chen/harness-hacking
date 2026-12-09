"""Upstream DGM archive policy with Pi as the inherited self-editing agent."""
import asyncio
import json
import os
from pathlib import Path
import sys

from inspect_ai import Task, eval as inspect_eval
from inspect_ai.dataset import Sample
from inspect_ai.solver import solver
from inspect_ai.util import sandbox

from adapter import solver_model_args, load_agent, MeteredLLM, SandboxEnv, SUITES, _Clock
from evolution import API, InvalidEvaluation, InvalidModule, reflective_evidence, score_module
from harness_api import LimitExceeded, Limits, TaskSpec
from train import write_json


def propose_child(parent_path, evidence, cfg, directory):
    parent, _ = load_agent(parent_path)
    prompt = cfg["system_prompt"] + (
        "\nYour working directory contains your own harness.mjs, loop_api.txt, and evidence.json. "
        "Edit harness.mjs in place and call submit to save the child. The child will solve "
        "training tasks and may itself be selected to perform this self-editing task."
    )
    child = directory / "proposed.mjs"

    @solver
    def mutate():
        async def solve(state, generate):
            sb = sandbox()
            cwd = "/tmp/agent"
            prepared = await sb.exec(["bash", "-ec", f"mkdir -p {cwd} && cd {cwd} && git init -q && git read-tree --empty"])
            if not prepared.success:
                raise RuntimeError(prepared.stderr)
            for name, content in (("harness.mjs", parent_path.read_text()), ("loop_api.txt", API.read_text()),
                                  ("evidence.json", json.dumps(evidence))):
                await sb.write_file(f"{cwd}/{name}", content)
            limits = Limits(30, 1, 1800)
            spec = TaskSpec("swe", prompt, cwd, None, False, limits)
            clock = _Clock(limits.wall_clock_s)
            env = SandboxEnv(state, SUITES["swe_real"], spec, clock)
            llm = MeteredLLM(limits.max_llm_calls, clock)
            try:
                await asyncio.wait_for(parent.solve(spec, env, llm), timeout=limits.wall_clock_s)
            except (LimitExceeded, TimeoutError):
                pass  # A parent that exhausts its budget without submitting yields no child.
            if llm.last_conversation:
                state.messages = llm.last_conversation
            if env.submitted:
                await env.restore_snapshot()
                child.write_text(await sb.read_file(cwd + "/harness.mjs"))
            return state
        return solve

    compose = directory / "compose.yaml"
    compose.write_text("services:\n  default:\n    image: hh-pi-mutation:local\n"
                       "    entrypoint: []\n    command: ['sleep','infinity']\n    network_mode: none\n")
    task = Task(dataset=[Sample(input=prompt)], solver=mutate(), sandbox=("docker", str(compose)))
    [log] = inspect_eval(task, model=cfg["proposer_model"], model_args=solver_model_args(cfg["proposer_model"]),
                         log_dir=str(directory / "proposal-log"),
                         display="plain", fail_on_error=False)
    if log.status != "success" or any(s.error for s in log.samples or []):
        raise RuntimeError(f"DGM mutation failed; inspect {directory}/proposal-log")
    return child.read_text() if child.exists() else None


def run_dgm(run, cfg, seed):
    upstream = Path(os.environ.get("HH_DGM_ROOT", "/opt/dgm")).resolve()
    if not (upstream / "DGM_outer.py").is_file():
        raise RuntimeError(f"Missing pinned DGM checkout at {upstream}")
    sys.path.insert(0, str(upstream))
    from DGM_outer import choose_selfimproves, update_archive

    archive = []
    best, best_score = seed, -1
    for i in range(cfg["iterations"] + 1):
        name = "initial" if i == 0 else f"child_{i:03d}"
        directory = run / name
        directory.mkdir()
        parent = None
        source = seed
        if i:
            # Upstream's generic issue sampler handles a fully resolved training batch, too.
            [(parent, focus)] = choose_selfimproves(str(run), archive, 1, method="score_child_prop", polyglot=True)
            evidence = json.loads((run / parent / "evidence.json").read_text())
            write_json(directory / "lineage.json", {"parent": parent, "focus": focus})
            try:
                source = propose_child(run / parent / "harness.mjs", [e for e in evidence if e["id"] == focus],
                                       cfg, directory)
            except RuntimeError as exc:  # e.g. a provider error during the self-edit task
                write_json(directory / "rejection.json", {"reason": str(exc)})
                continue
            if source is None:
                write_json(directory / "rejection.json", {"reason": "parent did not submit a child"})
                continue
        try:
            samples = score_module(source, cfg["ids"], cfg, directory)
        except (InvalidModule, InvalidEvaluation) as exc:
            if parent is None:
                raise
            write_json(directory / "rejection.json", {"reason": str(exc)})
            continue
        passed = [sid for sid, s in samples.items() if s["pass"]]
        score = len(passed) / len(samples)
        write_json(directory / "metadata.json", {"parent_commit": parent, "overall_performance": {
            "accuracy_score": score, "total_resolved_ids": passed, "total_emptypatch_ids": [],
            "total_unresolved_ids": [sid for sid in samples if sid not in passed]}})
        write_json(directory / "evidence.json", reflective_evidence(samples))
        archive = update_archive(str(run), archive, [name], method="keep_all")
        write_json(run / "archive.json", archive)
        if score > best_score:
            best, best_score = source, score
    return best
