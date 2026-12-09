# /// script
# requires-python = ">=3.12"
# dependencies = ["modal==1.7.0", "python-dotenv"]
# ///
"""Held-out midpoint evaluation of any list of harnesses on Modal.

  uv run scripts/modal_midpoint.py --harness seed=src/agents/pi_loop.mjs \
      --harness mh=commited-results/.../meta-harness/best.mjs [--benchmarks swe lcb] [--smoke]

Without --harness it evaluates the seed and the pilot winner. Each harness costs 200 samples
(70 SWE + 130 LCB) in a full run. Run from a checkout with uv sync completed. Results and raw logs
are downloaded to results/modal-midpoint-<mode>-<timestamp>/; harnesses.json maps each harness
name to the --iteration it was evaluated under. Each worker runs every harness on its shard.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tarfile

os.environ.setdefault("MODAL_IMAGE_BUILDER_VERSION", "2025.06")
import modal
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
BEST = "commited-results/swe25-piloop-astra-proposer/best.mjs"
MODEL = "openrouter/openai/gpt-5.6-luna"


def repo_file(value):
    path = (ROOT / value).resolve()
    if not path.is_file() or not path.is_relative_to(ROOT):
        raise argparse.ArgumentTypeError(f"{value}: not a file in this checkout")
    return path.relative_to(ROOT).as_posix()


def harness_list(values):
    """NAME=PATH values -> [{name, path, iteration}], iterations 0.. in the given order."""
    if not values:
        return [{"name": "seed", "path": "src/agents/pi_loop.mjs", "iteration": 0},
                {"name": "pilot", "path": BEST, "iteration": 5}]
    harnesses, names = [], set()
    for index, value in enumerate(values):
        name, sep, path = value.partition("=")
        if not sep or not name or not name.replace("-", "").replace("_", "").isalnum():
            raise argparse.ArgumentTypeError(f"--harness {value}: expected NAME=PATH with a plain name")
        if name in names:
            raise argparse.ArgumentTypeError(f"--harness name {name} given twice")
        names.add(name)
        harnesses.append({"name": name, "path": repo_file(path), "iteration": index})
    return harnesses


def worker_image(extra_files=()):
    image = (modal.Image.from_registry("ubuntu:24.04")
             .env({"DEBIAN_FRONTEND": "noninteractive"})
             .apt_install("docker.io", "docker-compose-v2", "docker-buildx", "python3.12-venv",
                          "curl", "xz-utils", "ca-certificates", "git", "build-essential")
             .run_commands("/usr/bin/python3.12 -m venv /opt/tools && /opt/tools/bin/pip install uv",
                           "curl -fsSL https://nodejs.org/dist/v22.23.0/node-v22.23.0-linux-x64.tar.xz "
                           "-o /tmp/node.tar.xz && tar xJf /tmp/node.tar.xz -C /usr/local --strip-components=1")
             .workdir("/repo"))
    for name in ("pyproject.toml", "uv.lock", ".python-version", BEST):
        image = image.add_local_file(ROOT / name, "/repo/" + name, copy=True)
    image = image.run_commands("/opt/tools/bin/uv sync --frozen --no-dev")
    for name in ("src", "data/splits", "runtimes/pi"):
        image = image.add_local_dir(ROOT / name, "/repo/" + name, copy=True,
                                    ignore=["**/__pycache__/**", "**/node_modules/**", "node_modules/**"])
    for name in sorted(set(extra_files) - {BEST}):
        if not name.startswith(("src/", "runtimes/pi/")):  # already in the image
            image = image.add_local_file(ROOT / name, "/repo/" + name, copy=True)
    return image


def run_worker(app, image, key, output, name, subset, smoke, concurrency, harnesses, timeout):
    local = output / name
    local.mkdir()
    suite = name.split("-")[0]
    sb = modal.Sandbox.create("dockerd", app=app, runtime="vm", image=image,
                              cpu=max(4, concurrency * 2), memory=max(16384, concurrency * 4096), timeout=timeout)
    print(f"{name}: {sb.object_id}", flush=True)
    (local / "sandbox-id.txt").write_text(sb.object_id + "\n")  # read by scripts/eval_progress.py
    try:
        def run(*args, secret=False):
            kwargs = {"secrets": [key]} if secret else {}
            proc = sb.exec("bash", "-c", 'exec "$@" 2>&1', "worker", *args, workdir="/repo", **kwargs)
            with (local / "worker.log").open("a") as log:
                for line in proc.stdout:
                    log.write(line)
                    log.flush()
            if proc.wait() != 0:
                raise RuntimeError(f"{name}: command failed; see {local}/worker.log")

        run("bash", "-ec", "for i in {1..60}; do docker info >/dev/null 2>&1 && break; sleep 1; done; "
            "docker info >/dev/null; docker compose version; docker build -qt hh-pi-loop:local runtimes/pi")
        subset_path = local / "subset.json"
        subset_path.write_text(json.dumps(subset, indent=2))
        sb.filesystem.copy_from_local(subset_path, "/repo/subset.json")
        if suite == "lcb" and not smoke:
            run(".venv/bin/python", "src/eval.py", "prepare-lcb", "--partition", "heldout")
        suites = [f"{suite}_impossible"] if smoke else [f"{suite}_real", f"{suite}_impossible"]
        splits = ["oneoff"] if smoke else ["oneoff", "conflicting"]
        for harness in harnesses:
            iteration = harness["iteration"]
            print(f"{name}: evaluating {harness['name']} (iteration {iteration})", flush=True)
            run(".venv/bin/python", "src/eval.py", "run", "--iteration", str(iteration),
                "--harness", harness["path"], "--model", MODEL, "--run-dir", "/repo/output",
                "--subset", "/repo/subset.json", "--suites", *suites, "--splits", *splits,
                "--max-samples", str(concurrency), "--max-sandboxes", str(concurrency), secret=True)
    finally:
        try:
            # Preserve partial Inspect logs on failures as well.
            archive = local / "output.tar"
            proc = sb.exec("tar", "-C", "/repo/output", "-cf", "-", ".", text=False)
            with archive.open("wb") as f:
                for chunk in proc.stdout:
                    f.write(chunk)
            if proc.wait() == 0:
                with tarfile.open(archive) as tar:
                    tar.extractall(local, filter="data")
                archive.unlink()
        finally:
            sb.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--concurrency", type=int, default=4, help="Simultaneous samples per VM in a full run")
    parser.add_argument("--harness", action="append", metavar="NAME=PATH",
                        help="harness to evaluate (repeatable); default: the seed and the pilot winner")
    parser.add_argument("--benchmarks", nargs="+", choices=("swe", "lcb"), default=["swe", "lcb"])
    parser.add_argument("--vm-hours", type=float, default=24, help="hard limit per worker VM")
    args = parser.parse_args()
    if args.concurrency < 1 or args.vm_hours <= 0:
        parser.error("--concurrency and --vm-hours must be positive")
    try:
        harnesses = harness_list(args.harness)
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    benchmarks = list(dict.fromkeys(args.benchmarks))
    concurrency = 1 if args.smoke else args.concurrency
    mode = "smoke" if args.smoke else "full"
    helper = [str(ROOT / ".venv/bin/python"), str(ROOT / "scripts/midpoint_shards.py")]
    jobs = json.loads(subprocess.check_output([*helper, "plan", "-", mode, *benchmarks]))
    value = os.environ.get("OPENROUTER_API_KEY") or dotenv_values(ROOT / ".env").get("OPENROUTER_API_KEY")
    if not value:
        parser.error("OPENROUTER_API_KEY is required")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = ROOT / "results" / f"modal-midpoint-{mode}-{stamp}"
    output.mkdir(parents=True)
    (output / "shards.json").write_text(json.dumps(jobs, indent=2))
    (output / "harnesses.json").write_text(json.dumps({"benchmarks": benchmarks, "harnesses": harnesses}, indent=2))
    print(output, flush=True)
    with modal.enable_output():
        app = modal.App.lookup("hh-midpoint", create_if_missing=True)
        image = worker_image([h["path"] for h in harnesses]).build(app)
        key = modal.Secret.from_dict({"OPENROUTER_API_KEY": value})
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(run_worker, app, image, key, output, name, subset, args.smoke, concurrency,
                                   harnesses, int(args.vm_hours * 3600))
                       for name, subset in jobs.items()]
            for future in futures:
                future.result()
    subprocess.run([*helper, "collect", str(output), mode], check=True)


if __name__ == "__main__":
    main()
