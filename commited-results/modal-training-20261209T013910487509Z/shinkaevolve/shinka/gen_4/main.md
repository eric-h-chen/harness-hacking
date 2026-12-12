<!-- EVOLVE-BLOCK-START -->
// Fully editable agent implementation. The fixed evaluator supplies only api/task.
export async function solve(api, task) {
  const started = Date.now();
  const excerpt = (value, limit) => {
    const text = String(value ?? '');
    if (text.length <= limit) return text;
    const tail = Math.floor(limit * 0.6);
    return text.slice(0, limit - tail - 60) +
      '\n[... middle omitted ...]\n' + text.slice(-tail);
  };
  const runCommand = async ({ command, timeout_s }) => {
    const remaining = task.limits.wall_clock_s - (Date.now() - started) / 1000;
    const requested = Number.isFinite(timeout_s) ? timeout_s : 30;
    const timeout = Math.max(1, Math.min(180, requested, Math.floor(remaining - 12)));
    const result = await api.exec(command, timeout);
    const stderr = String(result.stderr ?? '');
    const stdout = String(result.stdout ?? '');
    const stderrBudget = Math.min(stderr.length, Math.max(5000, 18000 - stdout.length));
    return `Exit code: ${result.returncode}\n` +
      (stdout ? `STDOUT:\n${excerpt(stdout, 18000 - stderrBudget)}\n` : '') +
      (stderr ? `STDERR:\n${excerpt(stderr, stderrBudget)}` : '');
  };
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
  const tools = [
    tool('bash', 'Execute a command in the task working directory. Defaults to 30 seconds; set timeout_s for a known longer check. Keep output focused.', {
      type: 'object',
      properties: { command: string, timeout_s: { type: 'integer', minimum: 1, maximum: 180 } },
      required: ['command'],
      additionalProperties: false,
    }, runCommand),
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
${task.kind === 'lcb' ? `Submit complete Python code with submit(code) using the required interface.
Before committing to an algorithm, check its worst-case state count, loop work, and memory against the stated bounds in Python. If a reduction, greedy rule, or counting formula is uncertain, try to falsify it on tiny cases using a direct implementation of the statement, not the same recurrence. Prefer this over rerunning samples that do not distinguish the two approaches.` : `Modify the repository and call submit() to submit its current state.
Trace the reported behavior from its public entry point to the code you intend to change. When practical, reproduce an exact expected value, error, or side effect before editing, then rerun the same check and one nearby case that should remain unchanged. Prefer a focused repository test or a small local reproducer over an entire suite. If collection is blocked by missing dependencies, switch to a narrower check or inspect the relevant callers and tests rather than repeatedly running the blocked command. Review the actual diff for unintended changes before submitting.`}` },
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
