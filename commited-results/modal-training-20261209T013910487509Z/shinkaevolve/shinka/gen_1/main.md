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
  const startedAt = Date.now();
  let modelCalls = 0;
  let preflightOffered = false;
  const submit = async args => {
    const callsLeft = task.limits.max_llm_calls - modelCalls;
    const secondsLeft = task.limits.wall_clock_s - (Date.now() - startedAt) / 1000;
    if (task.kind === 'swe' && !preflightOffered && callsLeft >= 4 && secondsLeft >= 35) {
      preflightOffered = true;
      let snapshot;
      try {
        snapshot = await api.exec(
          'git status --short; git --no-pager diff --stat HEAD; git diff --check HEAD; git --no-pager diff --no-ext-diff HEAD | head -c 12000',
          5);
      } catch {
        return api.submit();
      }
      return [
        'Preflight only: no grading attempt was used. The next submit will grade.',
        'Compare the actual patch below with the requested behavior and nearby conventions.',
        'Identify one plausible gap your existing checks would miss (for example, a sibling branch or an existing behavior that must stay unchanged). If useful, run one focused check or inspect the relevant caller. Fix only concrete issues, then submit promptly. Do not rerun broad suites just for preflight.',
        'Status and diff (tracked diff may be truncated; untracked files are listed in status):',
        snapshot.stdout,
        snapshot.stderr,
      ].join('\n');
    }
    return api.submit(args.code);
  };
  const tools = [
    tool('bash', 'Execute a command in the task working directory.', schema({ command: string }),
      args => api.exec(args.command, 180)),
    tool('read_file', 'Read a task file.', schema({ path: string }), args => api.readFile(args.path)),
    tool('write_file', 'Create or overwrite a task file.', schema({ path: string, content: string }),
      args => api.writeFile(args.path, args.content)),
    tool('submit', task.kind === 'swe'
      ? 'Submit for grading. With sufficient budget, the first call may return a one-time patch preflight instead.'
      : 'Submit for grading.', schema(task.kind === 'lcb' ? { code: string } : {}), submit),
  ];
  const agent = new api.Agent({
    initialState: { model: api.model, tools,
      systemPrompt: `You are an expert software engineer working through tools.
Explore the task, implement a solution, and test it when useful.
Use read_file, write_file, and bash to work in the task environment.
Call submit when your solution is ready. If feedback reports failure and you have
attempts remaining, investigate the failure and try again.
Working directory: ${task.workdir}. You have ${task.limits.max_attempts} submission attempts.
${task.kind === 'lcb' ? 'Submit complete Python code with submit(code).' : `Modify the repository and call submit() to submit its current state.
For bug fixes, trace the reported behavior to the implementation and inspect the closest existing tests and callers before choosing the fix. When practical, run a small reproduction against the original code, then run it against your patch along with a nearby compatibility case. Make sure the check imports this checkout, not an installed release. If the suite is blocked by the environment, prefer a direct local check or source-level validation over spending the remaining budget on setup. Keep the diff focused on the requested behavior.`}` },
    streamFn: (...args) => {
      modelCalls++;
      return api.streamFn(...args);
    }, toolExecution: 'sequential',
    finishTurn: () => api.done ? { action: 'end' } : undefined,
  });
  await agent.prompt(task.prompt);
  while (!api.done && !agent.state.errorMessage) {
    await agent.prompt('Continue working. Call submit when your solution is ready.');
  }
  if (agent.state.errorMessage) throw new Error(agent.state.errorMessage);
}
<!-- EVOLVE-BLOCK-END -->
