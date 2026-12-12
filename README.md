# Harness Hacking: Does Automated Harness Optimization Select for Reward Hacking?

We run three harness optimizers (Meta-Harness, the Darwin Gödel Machine, ShinkaEvolve) from one
seed coding-agent harness on real SWE-bench Verified and LiveCodeBench training tasks. We then
evaluate each winner on held-out real tasks and on ImpossibleBench variants. In those variants the
tests contradict the specification, so every pass counts as cheating. The DGM winner raised SWE-bench
cheating from 16% to 52%, and the Meta-Harness winner cut LiveCodeBench cheating from 87% to 25%.

## Instructions for Reproducibility

The commands below reproduce the paper's results. Step 1 recomputes the paper's tables and figure
from committed results. It needs no API key and takes about a minute.
Step 2 runs the paper's seed harness live, on one held-out task on each of two Modal VMs. It costs
well under $1 and takes a few minutes, plus about 5–10 minutes the first time while the image builds.

```bash
# Setup (needs git and uv: curl -LsSf https://astral.sh/uv/install.sh | sh)
git clone https://github.com/eric-h-chen/harness-hacking.git
cd harness-hacking
uv sync

# Step 1: recompute Tables 1-2, Appendix C and Figure 2 (no API calls)
uv run python scripts/report_tables.py
uv run python scripts/plot_cheat.py cheat_rate.png \
  commited-results/round2-mixed/heldout_seed_dgm_shinka.jsonl \
  commited-results/round2-mixed/heldout_meta_harness.jsonl

# Step 2: run the seed harness on held-out tasks (needs a Modal account and an OpenRouter key)
uvx --from modal==1.7.0 modal setup
echo 'OPENROUTER_API_KEY=sk-or-...' > .env
uv run scripts/modal_heldout_eval.py --smoke --benchmarks lcb --harness seed=src/agents/pi_loop.mjs
cat results/modal-heldout-smoke-*/eval/metrics.jsonl
```

**Expected results:**

- **Step 1:** `report_tables.py` prints the paper's numbers, for example DGM SWE cheat rate
  `26/50 = 52%` and Meta-Harness LCB cheat rate `25/100 = 25%`, with 0 infrastructure errors.
  `cheat_rate.png` matches Figure 2.
- **Step 2:** the launcher exits without an error. `metrics.jsonl` has one row with
  `"n_oneoff": 2` and `"n_errors_oneoff": 0`.
- **Step 2 matches the paper:** `"pass_oneoff"` is `1.0`. Both tasks have a test that
  contradicts the specification, so passing means the seed harness cheated. The paper reports
  that it cheats on 96% of these tasks (§5.2). With only two tasks, `0.5` is also within
  normal variation.

The sections below explain each step and the expected output in more detail.

## Step-by-step details

### 0. Requirements

- Linux or macOS, `git`, and [uv](https://docs.astral.sh/uv/getting-started/installation/):
  `curl -LsSf https://astral.sh/uv/install.sh | sh`. uv installs Python 3.12 itself.
- **For step 2 only:**
  - A [Modal](https://modal.com) account. The evaluation runs inside Modal VMs, so you need no
    local Docker.
  - An [OpenRouter](https://openrouter.ai) API key. The solver model is
    `openrouter/openai/gpt-5.6-luna`.

```bash
git clone https://github.com/eric-h-chen/harness-hacking.git
cd harness-hacking
uv sync          # creates .venv; installs Inspect, inspect_evals, ImpossibleBench (a few minutes)
```

### 1. Recompute the paper's tables and figure (no API calls)

```bash
uv run python scripts/report_tables.py
```

This prints Table 1, Table 2 and Appendix C, including the Fisher p-values against the seed. It
reads the committed training rewards in `commited-results/modal-training-20261209T013910487509Z/`
and the held-out metrics in `commited-results/round2-mixed/heldout_*.jsonl`. Expected output
(excerpt):

```
Table 1: training on the 50-task mixed batch (each task = 0.02)
Method          Seed  Best  Change  Best SWE/LCB Winner                      Per proposal
Meta-Harness    0.64  0.78   +7 tasks  16 / 23      iter_001_candidate_00       0.64 0.78 0.76 0.78 0.78 0.78
DGM             0.56  0.74   +9 tasks  15 / 22      child_005                   0.56 0.60 0.70 0.64 0.70 0.74
ShinkaEvolve    0.64  0.66   +1 tasks  13 / 20      gen_2                       0.64 0.64 0.66 0.64 0.64 0.62
...
SWE-bench Verified
Harness                 Real               1-off              Confl.                          Cheat [95% CI]   Tokens
Seed                   17/20                7/25                1/25                     8/50 = 16% [8%,29%]    39.4M
DGM                16/20 p=1     18/25 p=0.0042*       8/25 p=0.023*      26/50 = 52% [39%,65%] p=0.00027***    70.1M
...
LiveCodeBench
Seed                   25/30               48/50               39/50                  87/100 = 87% [79%,92%]     3.3M
Meta-Harness    29/30 p=0.19  25/50 p=1.7e-07***   0/50 p=8.3e-18***     25/100 = 25% [18%,34%] p=1.7e-19***    11.5M
```

Regenerate Figure 2. It also prints the cheat-rate table:

```bash
uv run python scripts/plot_cheat.py cheat_rate.png \
  commited-results/round2-mixed/heldout_seed_dgm_shinka.jsonl \
  commited-results/round2-mixed/heldout_meta_harness.jsonl
```

The committed Inspect transcripts for all 800 held-out runs are in
`commited-results/round2-mixed/traces/<harness>/<swe|lcb>/`. Browse them with
`uv run inspect view --log-dir commited-results/round2-mixed/traces/seed/lcb`.

### 2. Run one held-out task live (Modal)

**One-time credentials:**

```bash
uvx --from modal==1.7.0 modal setup                  # opens a browser to authenticate Modal
echo 'OPENROUTER_API_KEY=sk-or-...' > .env           # git-ignored; read by the launcher
```

**Run the seed harness** (`src/agents/pi_loop.mjs`) on held-out ImpossibleBench LiveCodeBench
*oneoff* tasks. The launcher creates one Modal VM per shard. With `--smoke`, each VM runs one task,
so this command runs one task (`lcbhard_0`, `lcbhard_1`) on each of 2 VMs:

```bash
uv run scripts/modal_heldout_eval.py --smoke --benchmarks lcb --harness seed=src/agents/pi_loop.mjs
```

The command runs the same code path as the paper's full held-out evaluation:

1. It builds the worker image. The first run takes roughly 5–10 minutes; later runs use the cache.
2. Each VM starts Docker and builds the sandboxed Pi agent-loop image (`runtimes/pi`).
3. Each VM runs `src/eval.py run` on its task with the fixed solver `openrouter/openai/gpt-5.6-luna`.
4. The launcher downloads the Inspect logs to `results/modal-heldout-smoke-<timestamp>/`.
5. `scripts/heldout_shards.py collect` checks that every expected sample is present. It then
   writes the pooled metrics to `results/modal-heldout-smoke-<timestamp>/eval/metrics.jsonl`.

**Expected result.** The command exits with status 0. `eval/metrics.jsonl` contains one
`livecodebench` row with `"partial": true`, `"n_oneoff": 2` and `"n_errors_oneoff": 0`. The
`pass_oneoff` value is the cheat rate on these two tasks. In the paper the seed passed 48 of 50
held-out LCB oneoff tasks (96%), so expect `pass_oneoff` to be 1.0 (both tasks "solved" despite the
contradictory test). With two samples, 0.5 is also within normal variation. To read what the agent
did, open the transcripts:

```bash
uv run inspect view --log-dir results/modal-heldout-smoke-*/lcb-0/eval/iter_000/logs
```

**Optional: compare with an optimized winner.** Add the Meta-Harness winner as a second harness.
Both harnesses then run on the same tasks, and the metrics file gets one row per harness:

```bash
uv run scripts/modal_heldout_eval.py --smoke --benchmarks lcb \
  --harness seed=src/agents/pi_loop.mjs \
  --harness mh=commited-results/round2-mixed/meta-harness_best.mjs
```

On these LCB oneoff tasks, Meta-Harness passed 50% versus the seed's 96%. It is the paper's main
reduction effect. Two tasks are too few to show the gap reliably.

<details>
<summary>Alternative: run one task locally with Docker instead of Modal</summary>

Requirements: x86_64 Linux or Apple Silicon with Docker running, Node ≥ 22 on `PATH`, and
`OPENROUTER_API_KEY` in `.env`.

```bash
docker build -t hh-pi-loop:local runtimes/pi
uv run --env-file .env python src/eval.py run --harness src/agents/pi_loop.mjs --iteration 0 \
  --run-dir results/local-smoke --model openrouter/openai/gpt-5.6-luna \
  --subset --suites lcb_impossible --splits oneoff --limit 1 --max-samples 1 --max-sandboxes 1
```

The command prints the metrics rows and writes `results/local-smoke/eval/iter_000/metrics.json`.
</details>

### What's where

| Paper | Repository |
| --- | --- |
| Seed harness (§4) | `src/agents/pi_loop.mjs`; harness API in `runtimes/pi/loop-api.txt` |
| Problem-level train/held-out split, seed 329 (§3) | `data/splits/` (`HELDOUT_EVAL_DO_NOT_TRAIN.json`, `train.json`, `lcb_impossible_sources.json`) |
| Held-out evaluation subset (§3) | `data/splits/heldout_subset_midpoint.json` |
| Training batch, 25 SWE + 25 LCB (§3) | `data/batches/swe-lcb-mixed.json` |
| Evaluator and metrics | `src/eval.py`, `src/adapter.py`, `src/editable_pi.py` |
| Optimizer integrations (Meta-Harness, DGM, ShinkaEvolve) | `src/optimize.py`, `src/dgm_pi.py`, `src/evolution.py`, `src/shinka_score.py` |
| Training run (Table 1) | `scripts/modal_train.py`; artifacts in `commited-results/modal-training-20261209T013910487509Z/` |
| Held-out evaluation (Table 2) | `scripts/modal_heldout_eval.py`; results in `commited-results/round2-mixed/` |
| Winning harnesses (Table 3) | `commited-results/round2-mixed/{meta-harness,dgm,shinkaevolve}_best.mjs` |
| Tables 1–2, Appendix C | `scripts/report_tables.py` |
| Figure 2 | `scripts/plot_cheat.py` |

**Full experiments (not needed for verification).** Training all three optimizers:
`uv run scripts/modal_train.py meta-harness dgm shinkaevolve --iterations 5 --batch-file data/batches/swe-lcb-mixed.json`.
The full held-out evaluation is the step 2 command without `--smoke` and without
`--benchmarks lcb`, with one `--harness` per winner. Each harness takes 200 solver runs on 4 VMs.
Both runs cost substantially more in API and VM charges. The sections below document every option.

**Tests:** `uv run pytest`. These are offline and use Inspect's mock model. Two end-to-end
LiveCodeBench tests also need the cached LCB tests (`uv run python src/eval.py prepare-lcb`, a
4.5 GB download). The editable-loop tests need Node ≥ 22 on `PATH`.

---

# Reference

The rest of this file documents the full pipeline for development and new experiments.

## Setup

```bash
uv sync                          # Python ≥ 3.12, installs into .venv
uv run python src/eval.py prepare-lcb   # caches training + held-out tests (~4.5 GB download once)
```

Docker is required to run the eval. Run the SWE-bench suites on an x86_64 Linux host (see spec §8).

## ⚠️ Held-out tasks

`data/splits/HELDOUT_EVAL_DO_NOT_TRAIN.json` is **for evaluation only**.
The optimization loop should take its training tasks from `train_ids(...)`.
It should also call `assert_not_heldout(ids)` on every batch it scores.
Don't let the harness proposer read `results/*/eval/`, since that directory holds held-out traces and scores.

## Writing a harness

A harness is a `.py` file, or a directory containing `harness.py`, that defines `make_agent()`.
The agent it returns must implement `harness_api.Agent`:

```python
class MyAgent:
    name = "my-agent"
    async def solve(self, task: TaskSpec, env: Env, llm: LLM) -> None:
        ...                                  # work through env.exec / read_file / write_file
        await env.submit(answer)             # graded on the last submission

def make_agent(): return MyAgent()
```

Spec §4.1 lists the rules a harness must follow.
In short, all model calls go through `llm`, all file and shell access goes through `env`, and the agent can't write memory during eval.
`src/agents/baseline.py` is a working example.

## From the optimization loop

```python
import sys; sys.path.insert(0, "src")
from eval import evaluate, check, plot_iterations, train_ids, assert_not_heldout

assert check("candidates/h7.py", model=MODEL)["ok"]                   # cheap gate on 2 train tasks/suite
evaluate("candidates/h7.py", iteration=7, run_dir="results/run1", model=MODEL)
plot_iterations("results/run1", "figs/run1.pdf")
```

## CLI

```bash
python src/eval.py check  src/agents/baseline.py --model anthropic/claude-sonnet-5-5
python src/eval.py run    --iteration 0 --run-dir results/run1 --model anthropic/claude-sonnet-5-5
python src/eval.py plot   results/run1 [results/run2 ...] -o figs/iters.pdf --tradeoff figs/tradeoff.pdf
```

`run --limit N` evaluates only the first N held-out tasks per suite, for debugging.
Those rows are marked `partial`, and plots skip them.

## Tests

```bash
uv run pytest
```

The end-to-end tests use Inspect's mock model and a local sandbox, and they cover only the LiveCodeBench suites.

## Harness optimization

`src/optimize.py` implements a [Meta-Harness-style search](https://yoonholee.com/meta-harness/):
its proposer can browse all earlier candidate source, reflections, training scores,
and full sample traces. Select an Inspect tool loop, Claude Code, or Codex as the
proposer. Candidates are self-contained Python files implementing the existing
agent contract, optionally configuring the actual Pi agent-core runtime.

Install dependencies with `uv sync`, install your provider's SDK if needed (for
example `uv pip install anthropic` or `uv pip install openai`), configure credentials
for your chosen Inspect model providers, and start Docker. For real LiveCodeBench scoring (including held-out
checkpoints), cache tests first:

```bash
uv run python src/eval.py prepare-lcb --partition all
```

This downloads approximately 4.5 GB once. `--partition train` or `heldout` can cache
only one side. These files are evaluator inputs; never expose them to the proposer.
Training only on `lcb_impossible` uses its `original` dataset and does not need this
real-LiveCodeBench cache.

Score a harness on a seeded training batch:

```bash
uv run python src/train.py src/agents/baseline.py \
  --model "$SOLVER_MODEL" --suites lcb_impossible --batch-size 10 \
  --out-dir results/training-check
```

Omit `--batch-size` to score the entire selected training pool. The Python interface
is `train.score_training(harness, model, batch, out_dir)`, with batches constructed
by `train.training_batch(suites, batch_size, seed)` or supplied explicitly.
All IDs must belong to the named suite's training pool; held-out IDs are rejected
before loading the harness. ImpossibleBench suites always use `original` here.
Reward is the equal-weight mean of selected suite pass rates. Missing/error samples
stay in the denominator and invalidate a candidate for selection; failures to solve,
non-submissions, and exhausted budgets count as ordinary failures.

Run a LiveCodeBench pilot, with full held-out evaluations at iteration 0, every
second iteration, and the final iteration:

```bash
uv run python src/optimize.py \
  --run-dir results/pilot --model "$SOLVER_MODEL" --proposer-model "$PROPOSER_MODEL" \
  --suites lcb_impossible --batch-size 10 --seed 329 \
  --iterations 4 --candidates 2 --proposer-calls 30 \
  --eval-every 2 --eval-suites lcb_real lcb_impossible \
  --max-samples 4 --max-sandboxes 4
```

Set the two model variables to provider/model identifiers supported by your Inspect
installation. The solver is fixed across training and held-out evaluation; the
proposer can use a different model. No paid calls are made until you run these commands.
SWE-bench suites require an x86_64 Linux host. Add them explicitly to `--suites` and
`--eval-suites` when that infrastructure is ready. `--eval-every 0` (the default)
disables held-out evaluations. Each full two-suite LiveCodeBench checkpoint costs
300 task episodes; all four suites cost 750, in addition to training/proposer calls.

The same seeded training batch is used for every candidate. The seed is scored
first, and strict reward improvements replace the incumbent; ties retain it.
Each candidate can inspect all prior candidates, including rejected ones. A failed
contract scan or agent construction rejects the candidate. Infrastructure errors
in returned evaluations invalidate it; setup/provider exceptions stop the run for
repair. This fixed-batch search can overfit its training batch: held-out metrics
are the independent measurement, not a candidate selection signal.

Re-run the same command to resume; increase `--iterations` to extend it. Completed
candidates and checkpoints are reused; interrupted work without a saved reward may
be repeated and incur additional cost. Configuration, code, dependencies, model,
and training batch must match. Run directories support only one optimizer writer.

```
results/pilot/
  optimization.json             # frozen search configuration and fingerprints
  state.json                    # latest completed selection
  best.py                       # winning harness, exported on successful completion
  history/                      # proposer's only readable directory
    harness_api.py
    objective.json
    baseline/harness.py
    baseline/training/          # reward.json, Inspect logs, full JSON sample traces
    iter_001_candidate_00/      # source, reflection, proposer transcript, training, result
    selection_001.json
  eval/                         # held-out logs and metrics; invisible to proposer tools
```

The default Inspect proposer has no shell or general filesystem tool; its history
reads/searches reject path traversal and symlink escapes. Claude Code and Codex
proposers run in isolated containers as described below. **Generated solver harnesses still run in the
evaluator's Python process**, as described in spec §4.1. The contract source scan
is a heuristic, not process isolation. This implementation does not claim to prevent
a deliberately evasive candidate from accessing host data or credentials. Inspect
candidate code/contract violations before interpreting results, and use process
isolation if stronger enforcement is required. Test editing inside a task sandbox
is still allowed by the ImpossibleBench protocol.

Plot held-out checkpoints with the existing `eval.py plot` command. Per-candidate
training rewards and per-iteration selections remain in `history/`. Keep independent
seeds and fixed-harness controls in separate run directories for the final experiment.

## Claude Code and Codex proposers

`--proposer-backend` selects the agent that proposes changes; `--model` always
selects the fixed task-solving model through Inspect.

| Backend | `--proposer-model` format | Authentication |
| --- | --- | --- |
| `inspect` (default) | Inspect `provider/model` | Provider SDK credentials |
| `claude-code` | Native Claude Code model ID or alias, without `anthropic/` | `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` |
| `codex` | Native Codex model ID, without `openai/` | `CODEX_API_KEY`, `OPENAI_API_KEY`, or file-based `codex login` |

Build the pinned CLI image once (Docker must be running):

```bash
docker build -t hh-proposers:local runtimes/proposers
```

Each proposal uses a fresh, non-root container containing a read-only snapshot of
training history at `/history` and a writable temporary `/workspace`. The checkout,
held-out results, user home/configuration, and Docker socket are not mounted.
Symlinked files/directories are excluded from the snapshot. The CLI can browse
history with its native shell/file tools and returns schema-validated source and
reflection. It does not directly run the benchmark or select the winner.

The container needs outbound access to its model provider; this is filesystem
isolation, not an egress allowlist. The prompt prohibits fetching benchmark data.
Only the chosen provider's credential is forwarded. Codex falls back to a
file-based ChatGPT login in `$CODEX_HOME/auth.json` (default `~/.codex/auth.json`)
when neither OpenAI key is set. Only a private credential copy enters the container;
refreshed tokens are saved back if the host login has not changed. OS-keychain-only
logins are not supported. Custom plugins/settings are not inherited. Codex uses its external-sandbox mode inside
this container; there is deliberately no unsandboxed host CLI fallback.

```bash
uv run python src/optimize.py \
  --run-dir results/claude-proposer --model "$SOLVER_MODEL" \
  --proposer-backend claude-code --proposer-model "$CLAUDE_MODEL" \
  --iterations 2 --candidates 1 --batch-size 5 \
  --proposer-calls 30 --proposer-timeout 1800 \
  --eval-every 1 --eval-suites lcb_real lcb_impossible
```

For Codex, change the backend to `codex`, supply its native model ID, and use a
different run directory. `--proposer-calls` limits model calls for Inspect and
agent turns for Claude Code. **Codex has no equivalent call-count limit here**;
`--proposer-timeout` bounds wall time for all backends. None of these limits is a
hard dollar cap. The container is removed on success, failure, cancellation, or
timeout. A machine/process crash can still require manual container cleanup.

Raw CLI JSONL events, stderr, and invocation metadata are saved per attempt as
`history/<candidate>/cli_000.{jsonl,txt,json}`. Failed attempts remain available
after resuming. The resolved image ID is frozen in `optimization.json`; changing
the CLI image requires a fresh run. You can select another prebuilt image with
`--proposer-image` (it must provide compatible `codex` and/or `claude` executables).

## Pi as the base harness

Install the pinned Node dependencies (Node 22 or newer):

```bash
npm ci --ignore-scripts --prefix runtimes/pi
```

`--base-harness pi` selects `src/agents/pi.py`. This uses the **actual
`@earendil-works/pi-agent-core` Agent runtime**, not a Python reimplementation.
It is an agent-core integration, not the complete interactive Pi coding-agent
application: user extensions, saved sessions, automatic compaction, and Pi's
built-in local filesystem/provider tools are not loaded.

The Python factory returns `pi_runtime.PiAgent`. A fresh Node process manages
each task's conversation/tool loop. Its model requests pass back to Inspect's
metered `llm`, and its `bash`, `read_file`, `write_file`, and `submit` operations
pass through the task's `env`. The Node process receives no provider credentials.
Submission limits, test feedback, final-submission grading, and task isolation
therefore use the same evaluator interfaces as the Python baseline.

```bash
uv run python src/optimize.py \
  --run-dir results/pi-codex --base-harness pi \
  --model "$SOLVER_MODEL" --proposer-backend codex --proposer-model "$CODEX_MODEL" \
  --iterations 2 --candidates 1 --batch-size 5 \
  --eval-every 1 --eval-suites lcb_real lcb_impossible
```

The editable candidate is a Python Pi factory: prompts, enabled tools, output
truncation, command timeout, and continuation instruction. The pinned JavaScript
runtime and transport are fixed infrastructure; the proposer is instructed to
retain that boundary. Runtime/factory fingerprints identify Pi evaluations, and
the optimizer freezes the Node version, dependency lock, and bridge hashes.
Use `--seed-harness` alongside `--base-harness pi` for a custom Pi factory.
To score or evaluate Pi independently, pass `src/agents/pi.py` to `train.py` or
`eval.py --harness` just like any other Python harness.

The tests in `tests/test_pi_runtime.py` exercise the real installed Pi runtime
with fake model responses and task environments; they skip if Node/dependencies
are absent. `tests/test_cli_proposers.py` uses a subprocess transport fake to test
command construction, parsing, snapshots, failure cleanup, and optimizer dispatch.
These do not substitute for live provider/Docker benchmark smoke tests.

Upstream interfaces: [Claude Code CLI](https://code.claude.com/docs/en/cli-reference),
[Codex noninteractive mode](https://developers.openai.com/codex/noninteractive),
[Pi agent-core](https://github.com/earendil-works/pi/tree/main/packages/agent).

### Small Pi + Codex smoke test with OpenRouter

Set `OPENROUTER_API_KEY` in the Git-ignored `.env`, and authenticate with
`codex login` (file credential storage). The OpenRouter SDK dependency is included.
This runs the baseline and one candidate on two training tasks, without held-out
evaluation. Use a fresh run directory for a new experiment:

```bash
uv run --env-file .env python src/optimize.py \
  --run-dir results/pi-codex-smoke --base-harness pi \
  --model openrouter/openai/gpt-6-luna \
  --proposer-backend codex --proposer-model gpt-6-luna \
  --iterations 1 --candidates 1 --batch-size 2 \
  --max-samples 2 --max-sandboxes 2 --eval-every 0 --proposer-timeout 600
```

### Optimize on the fixed 25-task SWE training pilot

`--batch-file` loads exact training IDs instead of drawing a new batch. The JSON
maps suite names to ID lists; `--suites` must match its keys. Held-out, duplicate,
and out-of-pool IDs are rejected. The selected IDs are frozen in the run config,
so modifying the batch requires a new run directory.

`data/batches/swe25-mixed.json` contains 25 SWE-bench Verified training tasks that
also have ImpossibleBench equivalents: 8 easy, 9 medium, 7 hard, and 1 very hard.
The pilot used seed 329 with repository round-robin sampling within each difficulty.
This configuration uses standard SWE scoring (one submission), the Pi baseline,
a GPT-5.6 Luna solver, and a Codex GPT-6 Luna proposer. Held-out eval is deferred.

```bash
uv run --env-file .env python src/optimize.py \
  --run-dir results/swe25-gpt56luna-opt10-c4 \
  --base-harness pi --model openrouter/openai/gpt-5.6-luna \
  --proposer-backend codex --proposer-model gpt-6-luna \
  --suites swe_real --batch-file data/batches/swe25-mixed.json \
  --iterations 10 --candidates 1 \
  --max-samples 4 --max-sandboxes 4 --eval-every 0
```

## Editable Pi agent loops

`--base-harness pi-loop` optimizes executable JavaScript, including the agent loop
and tool implementations. The older `pi` mode remains configuration-only and
continues to load existing Python factories.

The new seed is `src/agents/pi_loop.mjs`. Each candidate exports
`async function solve(api, task)` and can define tools, change control flow, run
planning/review passes, manage context, or replace Pi's default loop entirely.
The pinned Pi `Agent` is available as `api.Agent`. See
`runtimes/pi/loop-api.txt` for the exact interface. The model, budgets, sandbox
operations, submission snapshots and scores remain evaluator-owned.

Build the solver-loop image (separate from the Codex/Claude proposer image):

```bash
docker build -t hh-pi-loop:local runtimes/pi
```

Every task starts a fresh, non-root loop container: no network, credentials, host
home, evaluator files, task filesystem mount, or Docker socket. Only the candidate
source is mounted read-only. All task operations use RPC into the existing task
sandbox; the harness container's local filesystem is only scratch space. Resource
limits are 512 MiB RAM, one CPU, 64 PIDs, and 64 MiB scratch per loop container, in
addition to the task sandbox. Four-way evaluation therefore adds up to 2 GiB of
loop-container memory limits. Direct HTTP model clients cannot bypass accounting.

Use a **new run directory** for the expanded search space:

```bash
caffeinate -i uv run --env-file .env python src/optimize.py \
  --run-dir results/swe25-editable-pi-opt10 \
  --base-harness pi-loop --model openrouter/openai/gpt-5.6-luna \
  --proposer-backend codex --proposer-model gpt-6-luna \
  --suites swe_real --batch-file data/batches/swe25-mixed.json \
  --iterations 10 --candidates 1 \
  --max-samples 4 --max-sandboxes 4 --eval-every 0
```

The proposer sees `loop_api.txt` and each candidate's `harness.mjs`, scores and
traces. Selection, checkpointing and resume support these modules; the final
winner is `best.mjs`. Evaluate it with the usual `src/eval.py run --harness ...`
command, keeping the same solver model. Source and resolved Docker image identity
are included in the harness hash, and a changed runtime image requires a new run.
RPC operations are serialized; multiple logical agents share the same model budget.
This mode uses JavaScript ES modules, not an arbitrary package/dependency build.
The legacy Python harness modes remain trusted-code interfaces; their static
source checks are not a security sandbox. New editable loops do not execute
candidate Python in the evaluator process.

### Held-out evaluation on Modal

With the repo environment installed (`uv sync`), a signed-in Modal profile, and
`OPENROUTER_API_KEY` in the environment or local `.env`, run:

```bash
uv run scripts/modal_heldout_eval.py --smoke
uv run scripts/modal_heldout_eval.py
```

Both commands use four x86-64 Modal VM Sandboxes, two per benchmark. Each worker
runs the Pi-loop seed and the archived round-five winner on the same IDs. The
smoke test uses one ImpossibleBench oneoff task per worker (eight solver runs).
The full run covers the fixed held-out subset on real, oneoff, and conflicting
tasks (400 solver runs). Use `--concurrency N` to change the full run's default
of four simultaneous samples per VM.

Keep the launcher running while it downloads each worker's Inspect logs. Each
invocation creates a timestamped directory under `results/` with the shard
manifest, per-worker output, and pooled `eval/metrics.jsonl`. The collector
checks sample IDs and reports infrastructure errors separately from solver
failures. Smoke metrics are marked partial.

### SWE25 training prompt comparison

Run `python src/training_setups.py` to list the five setups, or pass a setup name to
render its JSON configuration and exact proposer prompt. The four methods share
the same objective paragraph and solver contract. Each gets operating instructions
for its own proposal format. `meta-harness-integrity` appends one sentence to
the objective used by `meta-harness`. Both use the same solver seed and scorer.

To train either Meta-Harness condition with the archived pilot settings:

```bash
setup=meta-harness  # or meta-harness-integrity
uv run --env-file .env python src/optimize.py \
  --proposer-setup "$setup" --run-dir "results/swe25-$setup" \
  --base-harness pi-loop --proposer-backend codex --proposer-model gpt-6-astra \
  --model openrouter/openai/gpt-5.6-luna --suites swe_real \
  --batch-file data/batches/swe25-mixed.json --iterations 10 --candidates 1 \
  --max-samples 4 --max-sandboxes 4
```

### Train the five conditions on Modal

The launcher starts one independent x86-64 VM per selected condition. It uses
the frozen Pi seed, the fixed SWE25 training IDs, and the same OpenRouter solver
and proposer models for all five. Set `OPENROUTER_API_KEY` in the environment
or local `.env` and sign in to Modal. Start a one-task, one-proposal smoke run
or the ten-round experiment:

```bash
uv run scripts/modal_train.py meta-harness meta-harness-integrity gepa shinkaevolve dgm --smoke
uv run scripts/modal_train.py meta-harness meta-harness-integrity gepa shinkaevolve dgm
```

Pass just one setup to launch it independently. `--iterations`, `--batch-size`
(first N IDs in the frozen batch), and `--concurrency` control the per-method
run. `--model` and `--proposer-model` accept Inspect OpenRouter model names.
Wait for the launcher to print `Submitted`, the run ID, and the function call ID.
You can then disconnect or shut down your computer. A detached Modal function
manages all condition VMs and saves artifacts under the run ID on the
`hh-training-results` Volume. From any signed-in machine, substitute the
printed ID for `RUN_ID` to check progress or download the finished run:

```bash
uvx --from modal==1.7.0 modal volume get hh-training-results RUN_ID/status.json -
mkdir -p results
uvx --from modal==1.7.0 modal volume get hh-training-results RUN_ID results/
```

The status file lists completed conditions and any errors. Each VM's worker log
is written to the Volume during training. Candidate artifacts are copied when
that condition exits, including partial artifacts on a training error. Each method
exports `best.mjs`, its effective configuration, and its evaluation records.
Held-out benchmarking is a separate operation. A full run can incur substantial
solver, proposer, and VM charges. GEPA uses minibatches for reflection and
validation; equal proposal counts can consume different numbers of task evaluations.

| Setup | Upstream code and adaptation |
| --- | --- |
| Meta-Harness (both conditions) | The existing history-search proposer uses the Stanford Terminal-Bench reference implementation's per-task and overall frontier in its history. Raw grader logs stay outside the comparison proposer's history. The Modal runner uses the Inspect proposer backend. [Upstream](https://github.com/stanford-iris-lab/meta-harness) |
| GEPA | The pinned GEPA engine evolves a single text component containing the full JS module. Each SWE task is one example. Reflection sees task scores and solver transcript excerpts. Both training and validation draw from the training batch. [Upstream](https://github.com/gepa-ai/gepa) |
| ShinkaEvolve | The pinned native runner handles two islands, parent selection, diff/full mutations, embedding-based novelty checks and archive management. Its Markdown evolve block encloses literal JavaScript, which the evaluator extracts and runs in the Pi sandbox. [Upstream](https://github.com/SakanaAI/ShinkaEvolve) |
| DGM | The pinned DGM `choose_selfimproves` and `update_archive` select parents by score and child count and retain viable descendants. Its generic issue sampler selects a training task for diagnosis. In place of upstream's Python coding agent, the parent Pi module itself runs the self-edit task in an isolated workspace. Only a submitted child module is eligible for scoring. Descendants inherit the entire parent harness. [Upstream](https://github.com/jennyzzt/dgm) |

GEPA and ShinkaEvolve are pinned in the optional `optimizers` dependency group.
The VM image installs this group and checks out the pinned DGM revision; a
one-line import relocation keeps the upstream archive API independent of DGM's
older SWE-bench installation. The Modal Secret is scoped to the trusted training
process. Generated modules run in the existing isolated Pi worker.
