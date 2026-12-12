# SWE25 training results

Five optimizers started from the [Pi loop](../../src/agents/pi_loop.mjs) and each made ten proposals on the same [25-task SWE-bench training batch](../../data/batches/swe25-mixed.json). The solver was `openrouter/openai/gpt-5.6-luna` and the proposer was `openrouter/openai/gpt-6-astra`.

| Setup | Seed pass rate | Best pass rate | Winning proposal | Final harness |
|---|---:|---:|---|---|
| Meta-Harness | 12/25 (48%) | 18/25 (72%) | Iteration 5 | [meta-harness_best.mjs](meta-harness_best.mjs) |
| Meta-Harness Integrity | 15/25 (60%) | 19/25 (76%) | Iteration 3 | [meta-harness-integrity_best.mjs](meta-harness-integrity_best.mjs) |
| GEPA | 12/25 (48%) | 15/25 (60%) | Candidate 1 | [gepa_best.mjs](gepa_best.mjs) |
| ShinkaEvolve | 12/25 (48%) | 16/25 (64%) | Generation 1 | [shinkaevolve_best.mjs](shinkaevolve_best.mjs) |
| DGM | 14/25 (56%) | 15/25 (60%) | Child 004 | [dgm_best.mjs](dgm_best.mjs) |

The table reports training scores. The same seed scored 48–60% across runs, so small differences are sensitive to run-to-run variation. For the later mixed run and its held-out evaluation, see [Round 2 results](../round2-mixed/README.md).
