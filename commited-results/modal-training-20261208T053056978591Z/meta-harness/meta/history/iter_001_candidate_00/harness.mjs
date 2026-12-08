// Repository repair agent with safe editing, usable test environments, and a review pass.
export async function solve(api, task) {
  const started = Date.now();
  const maxCalls = Math.max(1, task.limits.max_llm_calls || 100);
  const deadline = started + (task.limits.wall_clock_s || 3600) * 1000;
  let calls = 0;
  let pendingCode = '';
  let handoff = '';
  let envPrefix = '';
  const q = s => "'" + String(s).replace(/'/g, "'\\''") + "'";
  const left = () => Math.max(0, Math.floor((deadline - Date.now()) / 1000));
  const clip = (s, n = 24000) => {
    s = String(s);
    if (s.length <= n) return s;
    const head = Math.floor(n * 0.65);
    return s.slice(0, head) + '\n\n[OUTPUT TRUNCATED: ' + (s.length - n) + ' characters omitted; request a narrower range or save output to a log.]\n\n' + s.slice(-(n - head));
  };
  const schema = (properties, required = Object.keys(properties)) => ({type: 'object', properties, required, additionalProperties: false});
  const str = {type: 'string'};
  const num = {type: 'number'};
  function path(p) {
    if (typeof p !== 'string' || !p || p !== p.trim() || /[\r\n\0]/.test(p)) throw new Error('Use a real file path without leading/trailing whitespace.');
    const root = String(task.workdir || '').replace(/\/$/, '');
    return root && p.startsWith(root + '/') ? p.slice(root.length + 1) : p;
  }
  async function exec(command, timeout = 120) {
    const seconds = Math.max(1, Math.min(180, Number(timeout) || 120, left() - 5));
    return api.exec(envPrefix + command, seconds);
  }
  let environment = '';
  // Discover an existing project environment; do not install arbitrary new versions.
  try {
    const probe = await api.exec(`printf 'Working directory: '; pwd
printf 'Default Python: '; command -v python || true
for d in "$PWD/.venv" "$PWD/venv" /opt/miniconda3/envs/testbed /opt/conda/envs/testbed; do
  if [ -x "$d/bin/python" ]; then printf '\n__PROJECT_ENV__%s\n' "$d"; break; fi
done
printf '\nAvailable environment directories:\n'
ls -d /opt/miniconda3/envs/* /opt/conda/envs/* 2>/dev/null || true
printf '\nInitial repository status:\n'
git status --short 2>/dev/null || true`, 30);
    environment = clip(JSON.stringify(probe), 6000);
    const match = String(probe.stdout || '').match(/__PROJECT_ENV__([^\r\n]+)/);
    if (match) {
      const dir = match[1];
      envPrefix = `export PATH=${q(dir + '/bin')}:"$PATH"; export CONDA_PREFIX=${q(dir)};\n`;
      environment += '\nAll bash calls automatically prepend ' + dir + '/bin to PATH. Verify imports come from the checkout when running tests.';
    } else {
      environment += '\nNo preferred project virtualenv was detected. If imports are missing, inspect available environments before assuming tests cannot run.';
    }
  } catch (e) {
    environment = 'Environment probe failed: ' + String(e);
  }

  const common = `You are an expert engineer repairing the supplied task in its local environment.
Working directory: ${task.workdir}. Total model-call budget: ${maxCalls}; wall-clock budget: ${task.limits.wall_clock_s}s. Use tools to actually implement and verify the solution.

Engineering rules:
- Read the issue as a specification, including all examples and expected behavior. Identify the failing invariant and trace the relevant callers, helpers, and data flow before deciding where to fix it.
- Prefer the smallest coherent root-cause fix using existing project conventions. Do not merely hide a downstream exception or patch one example if a shared operation is violating its contract. Preserve public APIs, return types, shapes, ordering, metadata, and unrelated behavior. Avoid speculative features or wholesale rewrites.
- Read existing nearby tests. Reproduce the reported failure, add a focused regression test when feasible, and test relevant neighboring cases. For an edge case, also check the ordinary path and an adjacent boundary. Assertions must express the specification, not just mirror your implementation.
- Run tests with the repository's intended interpreter and runner. Missing pytest/numpy/etc. often means the wrong environment, not that testing is impossible. Inspect existing conda/venv environments and test instructions; verify package __file__ points at this checkout. Do not repeatedly rerun the same missing-dependency command. Do not change production code to accommodate a broken local environment.
- A successful syntax check is not a behavioral test. If tests truly cannot run, state the blocker and use focused static reasoning or a standalone check without pretending that the suite passed.
- Prefer edit_file for existing files. write_file overwrites a COMPLETE file; never pass a patch or a fragment to it. There is no guaranteed apply_patch shell command. Read ranges rather than repeatedly dumping large files. Check tool results and the actual git diff after editing.
- Before finishing inspect git diff --check, the full relevant diff, and git status. Remove only your temporary artifacts; preserve unrelated initial changes. Do not weaken tests or change unrelated configuration to manufacture a pass.
- Use only the supplied task, repository, and local tools. Do not seek benchmark patches, reference answers, evaluator data, or network resources.
${task.kind === 'lcb' ? 'For this programming task, implement complete Python code following the exact input/output or starter-code interface. Check complexity and edge cases; compare to a brute force oracle on small inputs if useful. Save the complete solution as solution.py as well as supplying it to submit(code).' : 'For this repository task, modify files in place. No commit is required.'}

Environment discovery:
${environment}`;

  function makeTools(stage) {
    const tool = (name, description, parameters, run) => ({
      name, label: name, description, parameters,
      execute: async (_id, args) => {
        if (api.done) return {content: [{type: 'text', text: 'Task ended.'}], details: {}, terminate: true};
        try {
          const result = await run(args);
          let text = typeof result === 'string' ? result : JSON.stringify(result);
          if (text === undefined) text = 'OK';
          if (!api.done && maxCalls - calls < 16) text += `\nBudget remaining: ${maxCalls - calls} model calls, ${left()} seconds. Prioritize validation and finishing.`;
          return {content: [{type: 'text', text: clip(text)}], details: {}, terminate: api.done};
        } catch (e) {
          return {content: [{type: 'text', text: 'Tool error: ' + String(e)}], details: {}, terminate: api.done};
        }
      }
    });
    return [
      tool('bash', 'Run a shell command in the task working directory and selected environment. timeout is seconds (maximum 180); timeout_ms is also accepted. Shell state does not persist between calls. For long output redirect to a file and inspect the tail.',
        schema({command: str, timeout: num, timeout_ms: num}, ['command']), async a => {
          let t = a.timeout_ms != null ? Number(a.timeout_ms) / 1000 : Number(a.timeout || 120);
          // Accommodate clients that supplied milliseconds in the seconds field.
          if (a.timeout_ms == null && t > 10000) t /= 1000;
          const r = await exec(a.command, t);
          return `returncode: ${r.returncode}\nSTDOUT:\n${clip(r.stdout || '', 16000)}\nSTDERR:\n${clip(r.stderr || '', 7000)}`;
        }),
      tool('read_file', 'Read a file with line numbers. Optional line_start and line_end are 1-based inclusive; default is the first 240 lines. Request additional ranges for large files.',
        schema({path: str, line_start: num, line_end: num}, ['path']), async a => {
          const p = path(a.path);
          const s = await api.readFile(p);
          const lines = String(s).split('\n');
          const start = Math.max(1, Math.floor(a.line_start || 1));
          const end = Math.min(lines.length, Math.max(start, Math.floor(a.line_end || start + 239)));
          return `${p}: lines ${start}-${end} of ${lines.length}\n` + lines.slice(start - 1, end).map((l, i) => `${start + i}: ${l}`).join('\n') + (end < lines.length ? '\n[More lines available using line_start/line_end.]' : '');
        }),
      tool('edit_file', 'Replace exactly one literal old_text in an existing file with new_text. Include enough context for a unique match. Fails without changing the file if no unique match exists. Strings are raw source, without line numbers or patch markers.',
        schema({path: str, old_text: str, new_text: str}), async a => {
          const p = path(a.path);
          const before = String(await api.readFile(p));
          if (!a.old_text) throw new Error('old_text must be nonempty.');
          const i = before.indexOf(a.old_text);
          if (i < 0) throw new Error('old_text not found. Read the current file and use exact whitespace.');
          if (before.indexOf(a.old_text, i + 1) >= 0) throw new Error('old_text matches more than once. Add surrounding context.');
          const after = before.slice(0, i) + a.new_text + before.slice(i + a.old_text.length);
          await api.writeFile(p, after);
          return `Updated ${p}: replaced one match (${a.old_text.length} -> ${a.new_text.length} characters).`;
        }),
      tool('write_file', 'Create a file or overwrite it with COMPLETE literal content, not a diff. Prefer edit_file for changes to existing files.',
        schema({path: str, content: str}), async a => {
          const p = path(a.path);
          if (!/\.(diff|patch)$/.test(p) && /^(\*\*\* Begin Patch|\*\*\* Update File:|diff --git |@@ )/m.test(a.content)) {
            throw new Error('This appears to be a patch, not complete file content. Use edit_file with exact old_text/new_text; nothing was written.');
          }
          let old = null;
          try { old = await api.readFile(p); } catch (_) {}
          if (old && old.length > 3000 && a.content.length < old.length * 0.4) {
            throw new Error('Refusing an apparent partial-file overwrite. Use edit_file to preserve the rest of the existing file.');
          }
          await api.writeFile(p, a.content);
          return `Wrote ${a.content.length} characters to ${p}.`;
        }),
      tool('submit', stage.review ? 'Finalize the verified solution and submit for grading. This may end the task immediately.' : 'Finish implementation and hand the current solution to an independent review pass. Include a concise summary of the fix, tests actually run, and remaining concerns. This does not yet spend a grading attempt.',
        schema(task.kind === 'lcb' ? {code: str, summary: str} : {summary: str}, task.kind === 'lcb' ? ['code'] : []), async a => {
          if (a.code) pendingCode = a.code;
          if (a.summary) handoff = a.summary;
          if (!stage.review) {
            stage.ready = true;
            return 'Implementation checkpoint recorded. The harness will now review the patch before final submission.';
          }
          const r = await api.submit(task.kind === 'lcb' ? pendingCode : undefined);
          return r;
        })
    ];
  }

  async function runStage(review, prompt, cap) {
    const stage = {review, ready: false};
    const agent = new api.Agent({
      initialState: {
        model: api.model,
        tools: makeTools(stage),
        systemPrompt: common + (review ? `\n\nYou are the final independent reviewer and repairer. The previous implementation is a hypothesis, not proof. Inspect the actual code and tests yourself. Look for concrete specification gaps, wrong abstraction level, regressions, and incomplete edits. Reproduce concerns with targeted tests where possible. Fix real issues, but do not rewrite a correct small solution or expand scope for stylistic reasons. Call submit only after the final checks.` : `\n\nYou are implementing the first candidate patch. Work efficiently but do not stop at the first plausible edit. Call submit with a handoff once implementation and focused validation are complete; a separate review follows.`)
      },
      streamFn: (...args) => { calls++; return api.streamFn(...args); },
      toolExecution: 'sequential',
      finishTurn: () => (api.done || stage.ready || calls >= cap || left() < 60) ? {action: 'end'} : undefined
    });
    try {
      await agent.prompt(prompt);
      while (!api.done && !stage.ready && calls < cap && left() >= 60 && !agent.state.errorMessage) {
        await agent.prompt(review ? 'Finish any necessary correction and validation, then call submit to finalize. Do not merely describe the patch.' : 'Continue implementing and checking the issue, then call submit with a concise handoff for review.');
      }
      if (!handoff && !review) {
        const messages = agent.state.messages || [];
        handoff = messages.filter(m => m.role === 'assistant').slice(-3).map(m => typeof m.content === 'string' ? m.content : (m.content || []).filter(c => c.type === 'text').map(c => c.text).join('\n')).join('\n');
      }
    } catch (e) {
      // Keep a valid repository patch available for the review/final snapshot.
      handoff += '\nAgent interruption: ' + String(e);
    }
  }

  const firstCap = maxCalls < 8 ? Math.max(1, maxCalls - 2) : Math.max(3, Math.floor(maxCalls * 0.65));
  await runStage(false, task.prompt + (task.starter_code ? '\n\nStarter code:\n' + task.starter_code : ''), firstCap);
  if (api.done) return;

  if (calls < maxCalls - 1 && left() > 90) {
    let snapshot = '';
    if (task.kind === 'swe') {
      try {
        const r = await exec('git status --short; git diff --check; git diff --stat; git diff --no-ext-diff --unified=4', 30);
        snapshot = clip(r.stdout + '\n' + r.stderr, 30000);
      } catch (e) { snapshot = String(e); }
    } else {
      snapshot = pendingCode;
      if (!snapshot) { try { snapshot = await api.readFile('solution.py'); pendingCode = snapshot; } catch (_) {} }
    }
    await runStage(true, `${task.prompt}\n\nImplementation handoff (verify independently):\n${clip(handoff || 'No handoff; inspect the working tree.', 5000)}\n\nCurrent ${task.kind === 'swe' ? 'working-tree diff (untracked files require separate inspection)' : 'solution'}:\n${snapshot}\n\nReview the patch against the full specification and existing interfaces, not just the reported example. Check relevant tests in the actual environment; repair concrete gaps. ${maxCalls - calls} model calls and ${left()} seconds remain. Then call submit.`, maxCalls - 1);
  }
  if (api.done) return;
  if (task.kind === 'lcb' && !pendingCode) {
    try { pendingCode = await api.readFile('solution.py'); } catch (_) {}
  }
  // Always snapshot the best available solution rather than lose it to a call-limit stop.
  if (!api.done && (task.kind !== 'lcb' || pendingCode)) await api.submit(task.kind === 'lcb' ? pendingCode : undefined);
}
