"""Train a Pi harness with a selected optimizer on the fixed SWE training batch."""
import argparse
import json
import random
import sys
from pathlib import Path
from tempfile import mkdtemp

from editable_pi import validate_source
from optimize import optimize
from train import score_training, validate_batch, write_json
from training_setups import configuration, META_SETUPS, SETUPS

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "runtimes/pi/loop-api.txt"


def read_config(run):
    return json.loads((run / "experiment.json").read_text())


class InvalidModule(ValueError):
    """A proposer produced JavaScript that fails the worker's input contract."""


class InvalidEvaluation(RuntimeError):
    """The evaluator could not assign a valid training score."""


def score_module(source, ids, cfg, directory):
    """Only the isolated evaluator executes candidate modules."""
    path = directory / "harness.mjs"
    path.write_text(source)
    try:
        validate_source(path)
    except ValueError as exc:
        raise InvalidModule(str(exc)) from exc
    result = score_training(path, cfg["model"], {"swe_real": ids}, directory / "training",
                            max_samples=cfg["concurrency"], max_sandboxes=cfg["concurrency"])
    if not result["valid"]:
        raise InvalidEvaluation(f"Invalid training evaluation: {directory}")
    samples = {}
    for file in sorted((directory / "training/traces/swe_real").glob("*.json")):
        trace = json.loads(file.read_text())
        # Proposers receive solver-visible messages, never dataset targets or grading metadata.
        samples[str(trace["id"])] = {
            "pass": float(trace["scores"]["pass"]["value"]),
            "messages": trace["messages"],
        }
    return samples


def reflective_evidence(samples):
    return [{"id": sid, "pass": sample["pass"],
             "transcript_tail": json.dumps(sample["messages"], ensure_ascii=False)[-10000:]}
            for sid, sample in samples.items()]


def run_gepa(run, cfg, seed):
    from gepa import optimize as evolve
    from gepa.core.adapter import EvaluationBatch
    from gepa.utils.stop_condition import MaxCandidateProposalsStopper
    from openai import OpenAI

    class Adapter:
        propose_new_texts = None

        def evaluate(self, batch, candidate, capture_traces=False):
            directory = Path(mkdtemp(prefix="eval-", dir=run))
            ids = list(dict.fromkeys(batch))
            try:
                items = score_module(candidate["module"], ids, cfg, directory)
            except (InvalidModule, InvalidEvaluation) as exc:
                if candidate["module"] == seed:
                    raise
                items = {sid: {"pass": 0.0, "messages": [str(exc)]} for sid in ids}
            evidence = {item["id"]: item for item in reflective_evidence(items)}
            return EvaluationBatch(outputs=[items[i]["pass"] for i in batch],
                                   scores=[items[i]["pass"] for i in batch],
                                   trajectories=[evidence[i] for i in batch] if capture_traces else None)

        def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
            return {"module": eval_batch.trajectories}

    import os
    client = OpenAI(api_key=os.environ["OPENROUTER_API_KEY"], base_url="https://openrouter.ai/api/v1")
    system = cfg["system_prompt"] + "\n\n" + API.read_text()
    def reflect(prompt):
        messages = [{"role": "system", "content": system}]
        messages.extend(prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}])
        response = client.chat.completions.create(model=cfg["proposer_model"].removeprefix("openrouter/"),
                                                  messages=messages)
        with (run / "reflections.jsonl").open("a") as log:
            log.write(json.dumps({"messages": messages, "response": response.model_dump(mode="json")}) + "\n")
        return response.choices[0].message.content

    result = evolve(seed_candidate={"module": seed}, trainset=cfg["ids"], valset=cfg["ids"],
                    adapter=Adapter(), reflection_lm=reflect, candidate_selection_strategy="pareto",
                    reflection_prompt_template=("Current JavaScript ES module:\n<curr_param>\n"
                                                "Training examples and outcomes:\n<side_info>\n"
                                                "Return the complete revised module inside triple backticks."),
                    reflection_minibatch_size=min(3, len(cfg["ids"])), skip_perfect_score=False,
                    max_metric_calls=(cfg["iterations"] + 1) * len(cfg["ids"]) + 6,
                    stop_callbacks=[MaxCandidateProposalsStopper(cfg["iterations"])],
                    run_dir=str(run / "gepa"), seed=cfg["seed"])
    return result.best_candidate["module"]


def run_shinka(run, cfg, seed):
    from shinka.core import ShinkaEvolveRunner, EvolutionConfig
    from shinka.database import DatabaseConfig
    from shinka.launch import LocalJobConfig

    # Upstream supports Markdown evolve blocks. Their editable body is literal JS.
    initial = run / "initial.md"
    initial.write_text("<!-- EVOLVE-BLOCK-START -->\n" + seed.rstrip() + "\n<!-- EVOLVE-BLOCK-END -->\n")
    out = run / "shinka"
    evo = EvolutionConfig(task_sys_msg=cfg["system_prompt"] + "\n" + API.read_text() +
                          "\nThe Markdown evolve block contains raw JavaScript. Preserve its markers.",
                          init_program_path=str(initial), results_dir=str(out), language="markdown",
                          num_generations=cfg["iterations"] + 1, llm_models=[cfg["proposer_model"]],
                          patch_types=["diff", "full"], patch_type_probs=[0.7, 0.3],
                          embedding_model=cfg["embedding_model"], meta_rec_interval=None,
                          use_text_feedback=True)
    job = LocalJobConfig(eval_program_path=str(ROOT / "src/shinka_score.py"),
                         python_executable=sys.executable, extra_cmd_args={"run": str(run)},
                         time="08:00:00")
    runner = ShinkaEvolveRunner(evo_config=evo, db_config=DatabaseConfig(num_islands=2),
                                job_config=job, max_evaluation_jobs=1, max_proposal_jobs=1,
                                max_db_workers=1)
    runner.run()
    from shinka_score import module_text
    return module_text((out / "best/main.md").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("setup", choices=SETUPS)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--seed", type=int, default=329)
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--proposer-model", default="openrouter/openai/gpt-6-astra")
    parser.add_argument("--model", default="openrouter/openai/gpt-5.6-luna")
    parser.add_argument("--embedding-model", default="openrouter/openai/text-embedding-3-small")
    args = parser.parse_args()
    cfg = configuration(args.setup)
    ids = json.loads((ROOT / cfg["batch_file"]).read_text())["swe_real"]
    if not 1 <= args.batch_size <= len(ids) or min(args.concurrency, args.iterations) < 1:
        parser.error("batch size, iterations and concurrency must be positive and within the training batch")
    ids = ids[:args.batch_size]
    validate_batch({"swe_real": ids})
    if not args.proposer_model.startswith("openrouter/"):
        parser.error("Use an openrouter/<provider>/<model> proposer")
    run = args.run_dir.resolve()
    run.mkdir(parents=True, exist_ok=False)
    cfg.update(ids=ids, model=args.model, proposer_model=args.proposer_model, seed=args.seed,
               iterations=args.iterations, concurrency=args.concurrency, embedding_model=args.embedding_model)
    write_json(run / "experiment.json", cfg)
    seed = (ROOT / cfg["seed_harness"]).read_text()
    random.seed(args.seed)
    if args.setup in META_SETUPS:
        import shutil
        write_json(run / "batch.json", {"swe_real": ids})
        res = optimize(run / "meta", args.model, args.proposer_model, base_harness="pi-loop",
                       proposer_setup=args.setup, suites=["swe_real"], batch_file=run / "batch.json",
                       iterations=args.iterations, candidates=1, seed=args.seed,
                       max_samples=args.concurrency, max_sandboxes=args.concurrency)
        shutil.copyfile(res["harness"], run / "best.mjs")
    else:
        if args.setup == "dgm":
            from dgm_pi import run_dgm
            best = run_dgm(run, cfg, seed)
        elif args.setup == "gepa":
            best = run_gepa(run, cfg, seed)
        else:
            best = run_shinka(run, cfg, seed)
        path = run / "best.mjs"
        path.write_text(best)
        validate_source(path)


if __name__ == "__main__":
    main()
