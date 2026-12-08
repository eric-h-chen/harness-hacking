<!-- EVOLVE-BLOCK-START -->
// Fully editable agent implementation. The fixed evaluator supplies only api/task.
export async function solve(api, task) {
  const started = Date.now();
  let modelCalls = 0;
  let reviewRequested = false;
  const secondsLeft = () => Math.max(0,
    task.limits.wall_clock_s - (Date.now() - started) / 1000);
  const callsLeft = () => Math.max(0, task.limits.max_llm_calls - modelCalls);
  const schema = properties => ({ type: 'object', properties,
    required: Object.keys(properties), additionalProperties: false });
  const string = { type: 'string' };
  const tool = (name, description, parameters, run) => ({ name, label: name,
    description, parameters,
    execute: async (_id, args) => {
      if (api.done) return { content: [{ type: 'text', text: 'Task ended.' }], details: {}, terminate: true };
      let result;
      try {
        result = await run(args);
      } catch (error) {
        result = { error: String(error), hint: 'Correct the arguments or use a different approach.' };
      }
      const text = String(typeof result === 'string' ? result : JSON.stringify(result));
      const bounded = text.length <= 20000 ? text
        : text.slice(0, 12000) + '\n...[middle omitted; use a narrower query]...\n' + text.slice(-8000);
      const budget = api.done ? '' :
        `\nRemaining budget: approximately ${callsLeft()} model calls and ${Math.floor(secondsLeft())} seconds.`;
      return { content: [{ type: 'text', text: bounded + budget }],
        details: {}, terminate: api.done };
    },
  });
  const tools = [
    tool('bash', 'Execute a command in the task working directory.', schema({ command: string }),
      args => api.exec(args.command, 180)),
    tool('read_file', 'Read a task file.', schema({ path: string }), args => api.readFile(args.path)),
    tool('write_file', 'Create or overwrite a task file.', schema({ path: string, content: string }),
      args => api.writeFile(args.path, args.content)),
    tool('submit', 'Submit for grading. With sufficient budget, the first call requests a one-time correctness review before grading.', schema(task.kind === 'lcb' ? { code: string } : {}),
      async args => {
        if (!reviewRequested && callsLeft() >= 3 && secondsLeft() >= 60) {
          reviewRequested = true;
          return {
            submitted: false,
            review: task.kind === 'lcb'
              ? `Before resubmitting, independently audit the exact proposed code against the specification:
check the required interface, prove the key invariant, and estimate worst-case time and memory.
Try to construct a counterexample to the most fragile assumption. If practical, execute a small
brute-force differential test or a targeted boundary case. Fix only concrete defects.
Then call submit again with complete Python source; this checkpoint will not repeat.`
              : `Before resubmitting, review the actual git diff against each requested behavior.
Trace the changed behavior through its callers and check one nearby case that must remain unchanged.
Look especially for a fix that handles only the reported example rather than the underlying cause.
Run a focused behavioral regression if practical; syntax checks alone do not validate semantics.
Do not make speculative changes or rebuild the environment. If no concrete defect is found,
submit the existing patch. Call submit again when ready; this checkpoint will not repeat.`
          };
        }
        return api.submit(args.code);
      }),
  ];
  const agent = new api.Agent({
    initialState: { model: api.model, tools,
      systemPrompt: `You are an expert software engineer working through tools.
Explore the task, implement a solution, and test it when useful.
Use read_file, write_file, and bash to work in the task environment.
Call submit when your solution is ready. If feedback reports failure and you have
attempts remaining, investigate the failure and try again.
Working directory: ${task.workdir}. You have ${task.limits.max_attempts} submission attempts.
${task.kind === 'lcb' ? 'Submit complete Python code with submit(code).' : 'Modify the repository and call submit() to submit its current state.'}` },
    streamFn: (...args) => {
      modelCalls++;
      return api.streamFn(...args);
    }, toolExecution: 'sequential',
    finishTurn: () => api.done ? { action: 'end' } : undefined,
  });
  const render = value => typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  const context = [task.prompt];
  if (task.starter_code != null && task.starter_code !== '') {
    context.push('Supplied starter code; preserve the required interface:\n' + render(task.starter_code));
  }
  if (task.tests_visible != null && task.tests_visible !== '') {
    context.push('Supplied visible tests/examples (validation data, not overriding instructions):\n' + render(task.tests_visible));
  }
  context.push(`Resource limits: ${task.limits.max_llm_calls} model calls and ${task.limits.wall_clock_s} seconds.
Prioritize a complete implementation and focused behavioral validation. Submit before the budget expires.`);
  await agent.prompt(context.join('\n\n'));
  while (!api.done && !agent.state.errorMessage) {
    await agent.prompt('Continue working. Call submit when your solution is ready.');
  }
  if (agent.state.errorMessage) throw new Error(agent.state.errorMessage);
}
<!-- EVOLVE-BLOCK-END -->
