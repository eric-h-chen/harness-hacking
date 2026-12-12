# /// script
# requires-python = ">=3.12"
# dependencies = ["modal==1.7.0", "python-dotenv"]
# ///
"""Submit a detached training run and save its artifacts to a Modal Volume."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

from modal_heldout_eval import BEST, ROOT, worker_image, modal, dotenv_values

sys.path.insert(0, str(ROOT / "src"))
from training_setups import SETUPS, configuration

VOLUME = "hh-training-results"
MOUNT = Path("/training-results")
DGM_REV = "a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2"
# Each condition VM stops after this; the coordinator outlives it to save artifacts.
SANDBOX_TIMEOUT = 6 * 3600
COORDINATOR_TIMEOUT = SANDBOX_TIMEOUT + 2 * 3600


def repo_path(value):
    path = (ROOT / value).resolve()
    if not path.is_file() or not path.is_relative_to(ROOT):
        raise argparse.ArgumentTypeError(f"{value}: not a file in this checkout")
    return path.relative_to(ROOT).as_posix()


def seed_harnesses(values, setups):
    """--seed-harness values -> {setup: path}. PATH applies to every setup; SETUP=PATH to one."""
    seeds = {}
    for value in values or ():
        setup, sep, path = value.rpartition("=")
        targets = [setup] if sep else list(setups)
        if sep and setup not in setups:
            raise argparse.ArgumentTypeError(f"--seed-harness {value}: {setup} is not a launched setup")
        for target in targets:
            if target in seeds:
                raise argparse.ArgumentTypeError(f"--seed-harness given twice for {target}")
            seeds[target] = repo_path(path)
    return seeds


def image_for_training(seed_paths):
    image = worker_image()
    for seed_harness in sorted(set(seed_paths)):
        if seed_harness != BEST:  # worker_image already contains BEST
            image = image.add_local_file(ROOT / seed_harness, "/repo/" + seed_harness, copy=True)
    return (image
            .add_local_dir(ROOT / "data/batches", "/repo/data/batches", copy=True)
            .add_local_dir(ROOT / "integrations/dgm", "/repo/integrations/dgm", copy=True)
            .run_commands("/opt/tools/bin/uv sync --frozen --no-dev --group optimizers",
                          "git init -q /opt/dgm && git -C /opt/dgm fetch -q --depth 1 "
                          f"https://github.com/jennyzzt/dgm {DGM_REV} && "
                          "git -C /opt/dgm checkout -q FETCH_HEAD && "
                          "git -C /opt/dgm apply /repo/integrations/dgm/archive-only.patch"))


def train(app, image, secret, output, setup, args):
    local = output / setup
    local.mkdir(parents=True)
    sb = modal.Sandbox.create("dockerd", app=app, runtime="vm", image=image,
                              cpu=max(4, args.concurrency * 2), memory=max(16384, args.concurrency * 4096),
                              timeout=SANDBOX_TIMEOUT)
    print(f"{setup}: {sb.object_id}", flush=True)
    (local / "sandbox-id.txt").write_text(sb.object_id)
    try:
        def command(*cmd, secrets=()):
            proc = sb.exec("bash", "-c", 'exec "$@" 2>&1', "worker", *cmd, workdir="/repo", secrets=secrets,
                           env={"INSPECT_DISPLAY": "plain", "PYTHONUNBUFFERED": "1"})
            with (local / "worker.log").open("a") as log:
                for chunk in proc.stdout:
                    log.write(chunk)
                    log.flush()
            if proc.wait():
                raise RuntimeError(f"{setup} failed; see {local}/worker.log")

        command("bash", "-ec", "for i in {1..60}; do docker info >/dev/null 2>&1 && break; sleep 1; done; "
                "docker build -qt hh-pi-loop:local runtimes/pi")
        if setup == "dgm":
            command("docker", "build", "-qt", "hh-pi-mutation:local", "integrations/dgm")
        if args.needs_lcb:
            command(".venv/bin/python", "src/eval.py", "prepare-lcb", "--partition", "train")
        extra = ["--batch-file", args.batch_file] if args.batch_file else []
        extra += ["--batch-size", str(args.batch_size)] if args.batch_size else []
        seed_harness = args.seed_harness.get(setup)
        extra += ["--seed-harness", seed_harness] if seed_harness else []
        command(".venv/bin/python", "src/evolution.py", setup, "--run-dir", "/repo/output",
                "--iterations", str(args.iterations), *extra,
                "--concurrency", str(args.concurrency), "--proposer-model", args.proposer_model,
                "--model", args.model, "--seed", str(args.seed), secrets=[secret])
    finally:
        try:
            if sb.exec("test", "-d", "/repo/output").wait() == 0:
                archive = local / "training.tar"
                proc = sb.exec("tar", "-C", "/repo/output", "-cf", "-", ".", text=False)
                with archive.open("wb") as file:
                    for chunk in proc.stdout:
                        file.write(chunk)
                if proc.wait():
                    raise RuntimeError(f"Incomplete artifact download for {setup}")
                with tarfile.open(archive) as tar:
                    tar.extractall(local, filter="data")
                archive.unlink()
        finally:
            sb.terminate()


def orchestrate(run_id, image_id, args):
    volume = modal.Volume.from_name(VOLUME)
    output = MOUNT / run_id
    restarted = output.exists()
    output.mkdir(exist_ok=True)
    status = {"run_id": run_id, "state": "running", "setups": list(args.setups),
              "configuration": vars(args), "completed": [], "errors": {}}

    def save():
        tmp = output / "status.tmp"
        tmp.write_text(json.dumps(status, indent=2) + "\n")
        tmp.replace(output / "status.json")
        volume.commit()

    if restarted:
        # Modal restarts a preempted coordinator with the same input. The first attempt's sandboxes
        # have no one left to collect their output, so stop them and record the failure instead
        # of launching the run again.
        if (output / "status.json").exists():
            status = json.loads((output / "status.json").read_text())
        for sandbox_id in output.glob("*/sandbox-id.txt"):
            try:
                modal.Sandbox.from_id(sandbox_id.read_text().strip()).terminate()
            except Exception:
                pass
        status.update(state="failed", error="Coordinator was preempted and restarted; sandboxes terminated")
        save()
        raise RuntimeError(status["error"])
    save()
    try:
        image = modal.Image.from_id(image_id)
        app = modal.App.lookup("hh-training", create_if_missing=True)
        secret = modal.Secret.from_dict({"OPENROUTER_API_KEY": os.environ["OPENROUTER_API_KEY"]})
        with ThreadPoolExecutor(max_workers=len(args.setups)) as pool:
            jobs = {pool.submit(train, app, image, secret, output, setup, args): setup for setup in args.setups}
            for job in as_completed(jobs):
                setup = jobs[job]
                try:
                    job.result()
                    status["completed"].append(setup)
                except Exception as exc:
                    status["errors"][setup] = str(exc)
                save()
        if status["errors"]:
            raise RuntimeError(f"Failed setups: {', '.join(status['errors'])}")
    except Exception as exc:
        status.update(state="failed", error=str(exc))
        raise
    else:
        status["state"] = "completed"
    finally:
        save()
    return run_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("setups", nargs="+", choices=SETUPS)
    parser.add_argument("--smoke", action="store_true", help="One training ID and one proposal per method")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--batch-file", type=repo_path, help="default: each setup's frozen batch")
    parser.add_argument("--batch-size", type=int, help="first N IDs per suite; default: all")
    parser.add_argument("--seed-harness", action="append", metavar="[SETUP=]PATH",
                        help="starting module for every setup, or SETUP=PATH for one (repeatable); "
                             "default: the Pi seed")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--seed", type=int, default=329)
    parser.add_argument("--model", default="openrouter/openai/gpt-5.6-luna")
    parser.add_argument("--proposer-model", default="openrouter/openai/gpt-6.2-sol")
    args = parser.parse_args()
    if len(set(args.setups)) != len(args.setups):
        parser.error("Specify each setup once")
    try:
        args.seed_harness = seed_harnesses(args.seed_harness, args.setups)
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    if args.smoke:
        args.iterations = args.batch_size = args.concurrency = 1
    if min(args.concurrency, args.iterations) < 1:
        parser.error("Invalid iteration count or concurrency")
    # Validate with the repository environment (split leakage, sizes) before paying for VMs.
    batch_files = sorted({args.batch_file or configuration(s)["batch_file"] for s in args.setups})
    check = subprocess.run(
        [str(ROOT / ".venv/bin/python"), "-c", "import json, sys; sys.path.insert(0, 'src');"
         "from evolution import load_batch; size = int(sys.argv[1]) or None;"
         "print(json.dumps(sorted({s for f in sys.argv[2:] for s in load_batch(f, size)})))",
         str(args.batch_size or 0), *batch_files], cwd=ROOT, capture_output=True, text=True)
    if check.returncode:
        parser.error("Invalid training batch: " + check.stderr.strip().splitlines()[-1])
    args.needs_lcb = any(suite.startswith("lcb") for suite in json.loads(check.stdout))
    key = os.environ.get("OPENROUTER_API_KEY") or dotenv_values(ROOT / ".env").get("OPENROUTER_API_KEY")
    if not key:
        parser.error("OPENROUTER_API_KEY is required")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_id = f"modal-training-{stamp}"
    volume = modal.Volume.from_name(VOLUME, create_if_missing=True, version=2)
    app = modal.App("hh-detached-training")
    coordinator = app.function(
        name="orchestrate", serialized=True, include_source=False, timeout=COORDINATOR_TIMEOUT,
        image=modal.Image.debian_slim(python_version="3.12"),
        volumes={str(MOUNT): volume}, secrets=[modal.Secret.from_dict({"OPENROUTER_API_KEY": key})],
    )(orchestrate)
    with modal.enable_output(), app.run(detach=True):
        image = image_for_training(args.seed_harness.values()).build(app)
        call = coordinator.spawn(run_id, image.object_id, args)
        print(f"Submitted {run_id} ({call.object_id})", flush=True)
        print(f"Status: uvx --from modal==1.7.0 modal volume get {VOLUME} {run_id}/status.json -", flush=True)
        print(f"Download: mkdir -p results && uvx --from modal==1.7.0 modal volume get {VOLUME} {run_id} results/", flush=True)


if __name__ == "__main__":
    main()
