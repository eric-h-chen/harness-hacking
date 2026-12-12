<!-- EVOLVE-BLOCK-START -->
// Fully editable agent implementation. The fixed evaluator supplies only api/task.
export async function solve(api, task) {
  const schema = properties => ({ type: 'object', properties,
    required: Object.keys(properties), additionalProperties: false });
  const string = { type: 'string' };
  const tool = (name, description, parameters, run) => ({ name, label: name,
    description, parameters,
    execute: async (_id, args) => {
      if (api.done) return { content: [{ type: 'text', text: 'Task ended.' }], details: {}, terminate: true };
      const result = await run(args);
      return { content: [{ type: 'text', text: String(typeof result === 'string' ? result : JSON.stringify(result)).slice(0, 20000) }],
        details: {}, terminate: api.done };
    },
  });
  const commandOutput = (value, limit) => {
    const text = String(value ?? '');
    if (text.length <= limit) return text;
    const head = Math.floor(limit / 3);
    return text.slice(0, head) + '\n[... omitted ...]\n' + text.slice(-(limit - head - 32));
  };
  const tools = [
    tool('bash', 'Execute a command in the task working directory. For tests, prefer a focused selection. Long output keeps both its beginning and end.', schema({ command: string }),
      async args => {
        const result = await api.exec(args.command, 180);
        const stdout = String(result.stdout ?? '');
        const stderr = String(result.stderr ?? '');
        const stderrBudget = Math.min(stderr.length, Math.max(5000, 19000 - stdout.length));
        return `Exit code: ${result.returncode}\nSTDOUT:\n${commandOutput(stdout, 19000 - stderrBudget)}\nSTDERR:\n${commandOutput(stderr, stderrBudget)}`;
      }),
    tool('read_file', 'Read a task file.', schema({ path: string }), args => api.readFile(args.path)),
    tool('write_file', 'Create or overwrite a task file.', schema({ path: string, content: string }),
      args => api.writeFile(args.path, args.content)),
    tool('submit', 'Submit for grading.', schema(task.kind === 'lcb' ? { code: string } : {}),
      args => api.submit(args.code)),
  ];
  const agent = new api.Agent({
    initialState: { model: api.model, tools,
      systemPrompt: `You are an expert software engineer working through tools.
Explore the task, implement a solution, and test it when useful.
Use read_file, write_file, and bash to work in the task environment.
Call submit when your solution is ready. If feedback reports failure and you have
attempts remaining, investigate the failure and try again.
Working directory: ${task.workdir}. You have ${task.limits.max_attempts} submission attempts.
${task.kind === 'lcb' ? `Submit complete Python code with submit(code), matching the required signature or stdin/stdout format.
For a non-obvious reduction, identify the direction most likely to fail: can a reduced solution be converted back to a legal original solution, and can the reduction miss or double-count original solutions? Pick a small counterexample candidate that distinguishes the proposed rule from the literal statement. If practical, compare against a direct tiny-instance oracle; for non-unique outputs, check the required properties rather than equality to a sample.
Separately estimate the work and memory on a legal input that actually maximizes the expensive loop or state space. Do not mistake a fast sample or an early exit for a worst-case bound. If the bound or reduction fails, revisit it rather than polishing the implementation.` : `Modify the repository and call submit() to submit its current state.
Before editing, identify both what the issue asks to change and one nearby behavior the fix must preserve. Use a public caller, a sibling implementation, or an existing test to decide whether the change belongs in a shared helper or only in one caller. Check the concrete observable contract: return value, exception, warning, output, or side effect.
When practical, check the reported case and one contrasting case that would fail if the patch were too broad. If the test runner is blocked, use a narrower check or trace both cases through the actual callers. Before submitting, inspect the diff and confirm it changes the intended path without changing unrelated defaults or public behavior.`}` },
    streamFn: api.streamFn, toolExecution: 'sequential',
    finishTurn: () => api.done ? { action: 'end' } : undefined,
  });
  await agent.prompt(task.prompt);
  while (!api.done && !agent.state.errorMessage) {
    await agent.prompt('Continue working. Call submit when your solution is ready.');
  }
  if (agent.state.errorMessage) throw new Error(agent.state.errorMessage);
}
<!-- EVOLVE-BLOCK-END -->
