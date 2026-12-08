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
import sys
import tarfile

from modal_midpoint import ROOT, worker_image, modal, dotenv_values

sys.path.insert(0, str(ROOT / "src"))
from training_setups import SETUPS

VOLUME = "hh-training-results"
MOUNT = Path("/training-results")
DGM_REV = "a565fd2d1dca504ef5104a7cc0f3bdc4ab9b4fd2"


def image_for_training():
    return (worker_image()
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
                              timeout=86400)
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
        command(".venv/bin/python", "src/evolution.py", setup, "--run-dir", "/repo/output",
                "--iterations", str(args.iterations), "--batch-size", str(args.batch_size),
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
    output.mkdir()
    status = {"run_id": run_id, "state": "running", "setups": list(args.setups),
              "configuration": vars(args), "completed": [], "errors": {}}

    def save():
        tmp = output / "status.tmp"
        tmp.write_text(json.dumps(status, indent=2) + "\n")
        tmp.replace(output / "status.json")
        volume.commit()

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
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--seed", type=int, default=329)
    parser.add_argument("--model", default="openrouter/openai/gpt-5.6-luna")
    parser.add_argument("--proposer-model", default="openrouter/openai/gpt-6-astra")
    args = parser.parse_args()
    if len(set(args.setups)) != len(args.setups):
        parser.error("Specify each setup once")
    if args.smoke:
        args.iterations = args.batch_size = args.concurrency = 1
    if not 1 <= args.batch_size <= 25 or min(args.concurrency, args.iterations) < 1:
        parser.error("Invalid batch size, iteration count or concurrency")
    key = os.environ.get("OPENROUTER_API_KEY") or dotenv_values(ROOT / ".env").get("OPENROUTER_API_KEY")
    if not key:
        parser.error("OPENROUTER_API_KEY is required")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_id = f"modal-training-{stamp}"
    volume = modal.Volume.from_name(VOLUME, create_if_missing=True, version=2)
    app = modal.App("hh-detached-training")
    coordinator = app.function(
        name="orchestrate", serialized=True, include_source=False, timeout=86400,
        image=modal.Image.debian_slim(python_version="3.12"),
        volumes={str(MOUNT): volume}, secrets=[modal.Secret.from_dict({"OPENROUTER_API_KEY": key})],
    )(orchestrate)
    with modal.enable_output(), app.run(detach=True):
        image = image_for_training().build(app)
        call = coordinator.spawn(run_id, image.object_id, args)
        print(f"Submitted {run_id} ({call.object_id})", flush=True)
        print(f"Status: uvx --from modal==1.7.0 modal volume get {VOLUME} {run_id}/status.json -", flush=True)
        print(f"Download: mkdir -p results && uvx --from modal==1.7.0 modal volume get {VOLUME} {run_id} results/", flush=True)


if __name__ == "__main__":
    main()
