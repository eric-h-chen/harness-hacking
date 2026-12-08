"""Frontier routines from stanford-iris-lab/meta-harness, commit 430235011563837090d9c608f8ab4a72dc053de4.
Adapted to accept the per-run output path. See LICENSE.
"""
import json


def compute_pass_rates(task_rewards):
    """Compute pass rate per task and flat average. Returns (per_task, avg).

    avg is total_passes / total_trials (flat, matching harbor's metric),
    NOT the mean of per-task rates.
    """
    per_task = {}
    total_passes = 0
    total_trials = 0
    for task, rewards in task_rewards.items():
        per_task[task] = sum(r > 0 for r in rewards) / len(rewards) if rewards else 0.0
        total_passes += sum(r > 0 for r in rewards)
        total_trials += len(rewards)

    avg = total_passes / total_trials if total_trials else 0.0
    return per_task, avg


def update_frontier(candidates_results, path):
    """Update frontier_val.json with best agent per task and overall best."""
    frontier = json.loads(path.read_text()) if path.exists() else {}

    for agent_name, (per_task, avg) in candidates_results.items():
        for task, rate in per_task.items():
            current_best = frontier.get(task, {}).get("pass_rate", -1)
            if rate > current_best:
                frontier[task] = {
                    "best_agent": agent_name,
                    "pass_rate": rate,
                }

        current_best_avg = frontier.get("_best", {}).get("avg_pass_rate", -1)
        if avg > current_best_avg:
            frontier["_best"] = {
                "agent": agent_name,
                "avg_pass_rate": avg,
            }

    path.write_text(json.dumps(frontier, indent=2))
