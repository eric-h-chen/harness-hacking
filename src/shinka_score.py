"""LocalJobConfig evaluator for ShinkaEvolve's per-generation worker."""
import argparse
from pathlib import Path

from evolution import InvalidModule, read_config, reflective_evidence, score_module
from train import write_json


FEEDBACK_CHARS = 20000


def feedback_text(evidence):
    """Plain text (no re-escaping), so every task's excerpt fits within the budget."""
    text = "\n\n".join(f"## {e['id']} pass={e['pass']}\n{e['transcript_tail']}" for e in evidence)
    return text[:FEEDBACK_CHARS]


def module_text(text):
    start, end = "<!-- EVOLVE-BLOCK-START -->", "<!-- EVOLVE-BLOCK-END -->"
    lines = text.strip().splitlines()
    if not lines or lines[0] != start or lines[-1] != end:
        raise InvalidModule("Expected one Markdown evolve block containing JavaScript")
    return "\n".join(lines[1:-1]) + "\n"


def main():
    p = argparse.ArgumentParser()
    for name in ("program_path", "results_dir", "run"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    cfg = read_config(args.run)
    out = args.results_dir
    out.mkdir(parents=True, exist_ok=True)
    try:
        source = module_text(args.program_path.read_text())
        items = score_module(source, cfg["ids"], cfg, out)
        # Split the feedback budget across tasks so every training task is represented.
        feedback = reflective_evidence(items, tail_chars=max(200, FEEDBACK_CHARS // len(items) - 200))
        score = sum(item["pass"] for item in items.values()) / len(items)
        valid, error = True, None
    except InvalidModule as exc:
        feedback, score, valid, error = [], 0, False, str(exc)
    write_json(out / "metrics.json", {"combined_score": score, "public": {"tasks": len(cfg["ids"])},
               "text_feedback": feedback_text(feedback) if valid else error})
    write_json(out / "correct.json", {"correct": valid, "error": error})


if __name__ == "__main__":
    main()
