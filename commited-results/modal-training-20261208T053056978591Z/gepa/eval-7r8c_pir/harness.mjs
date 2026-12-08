export async function solve(api, task) {
  const limits = task.limits || {};
  const maxCalls = limits.max_llm_calls || 40;
  const deadline = Date.now() + (limits.wall_clock_s || 1200) * 1000;
  const isLCB = task.kind === "lcb";
  let calls = 0;
  let submissions = 0;
  let reviewed = false;
  let savedCode = null;

  const remainingSeconds = () => Math.max(0, (deadline - Date.now()) / 1000);
  const schema = (properties, required = Object.keys(properties)) => ({
    type: "object", properties, required, additionalProperties: false
  });
  const str = { type: "string" };
  const clip = (value, limit = 24000) => {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    if (!text) return "OK";
    if (text.length <= limit) return text;
    return text.slice(0, Math.floor(limit * 0.65)) +
      "\n... OUTPUT TRUNCATED; request a narrower range ...\n" +
      text.slice(-Math.floor(limit * 0.35));
  };
  const exec = async (command, timeout = 60) => api.exec(
    command, Math.max(1, Math.min(180, timeout, Math.floor(remainingSeconds() - 3)))
  );

  const tools = [
    {
      name: "bash",
      description: "Run a shell command in the task working directory. Batch related inspections. Use focused tests and bounded output.",
      parameters: schema({
        command: str,
        timeout: { type: "integer", minimum: 1, maximum: 180 }
      }, ["command"])
    },
    {
      name: "read_file",
      description: "Read a file, optionally a one-based inclusive line range.",
      parameters: schema({
        path: str,
        start_line: { type: "integer", minimum: 1 },
        end_line: { type: "integer", minimum: 1 }
      }, ["path"])
    },
    {
      name: "write_file",
      description: "Create or overwrite a file with complete contents.",
      parameters: schema({ path: str, content: str })
    },
    {
      name: "edit_file",
      description: "Replace exactly one occurrence of old_text with new_text. Fails without editing if the match is missing or ambiguous.",
      parameters: schema({ path: str, old_text: str, new_text: str })
    },
    {
      name: "submit",
      description: isLCB
        ? "Submit complete Python source, either as code or from a saved file path. The first request may trigger a final review before grading."
        : "Submit the current repository changes. The first request may trigger a final review before grading.",
      parameters: isLCB
        ? schema({ code: str, path: str }, [])
        : schema({})
    }
  ];

  const system = `You are an expert engineer solving the supplied task in ${task.workdir}.
Use tools to implement and validate a complete solution, then call submit.
You have at most ${maxCalls} model calls, ${limits.max_attempts || 1} grading attempts, and ${limits.wall_clock_s || 1200} seconds. Tool results are evidence; do not assume a command or test succeeded.

Workflow:
1. Extract the precise behavioral requirements, including input/output contracts and compatibility constraints.
2. Inspect the relevant implementation, callers, and nearby tests. Make a concrete root-cause hypothesis before editing.
3. Implement the smallest coherent fix at the layer responsible for the broken invariant. Do not merely suppress a symptom, broadly catch exceptions, or add speculative special cases.
4. Validate the reported case AND neighboring cases that could disprove your hypothesis. Read the actual test output.
5. Review the final changes against every requirement and submit before resources run out.

Be efficient: batch related shell inspections, use targeted searches, and avoid dumping entire trees or large files. Reserve time for implementation and validation, not just exploration. Do not repeatedly attempt unavailable dependencies or run an entire large test suite. If tests are blocked, check for an existing local interpreter/environment once, then use feasible focused checks and explicitly distinguish untested assumptions from verified behavior.
Do not access benchmark data, reference answers, or evaluator internals. Do not alter tests to hide a failure.

${isLCB ? `Algorithmic task:
- Derive the algorithm and justify its complexity against the largest allowed inputs before coding.
- Match the supplied starter signature exactly, or use stdin/stdout when specified. Include necessary imports. Submit only complete Python source.
- Check boundary cases, duplicates, ordering, empty/minimal inputs where allowed, and numeric limits.
- When practical, compare the optimized algorithm with a simple independent brute-force oracle on many small random cases. Sample success alone is not sufficient.
- Save the solution in solution.py early so that a complete answer is available even near the call limit.` :
`Repository task:
- Read existing tests and conventions before selecting an implementation.
- Trace the faulty value through its producers and consumers. Preserve type, shape, metadata, ordering, and public API contracts; fixing a downstream crash is insufficient if an upstream transformation remains wrong.
- Use existing library abstractions rather than inventing parallel behavior. Verify assumptions about dependency APIs from local code or runtime, not memory.
- Add a focused regression test when feasible, including a nearby unaffected case. Run the relevant existing tests.
- Inspect git diff before submitting. Avoid unrelated refactoring, dependency changes, or weakening existing behavior.
- Missing test dependencies are an environment limitation, not evidence that the patch works. In that case perform a careful static contract review and the strongest runnable targeted check.`}`;

  let prompt = task.prompt || "";
  if (isLCB && task.starter_code) {
    prompt += "\n\nSupplied starter code:\n" +
      (typeof task.starter_code === "string" ? task.starter_code : JSON.stringify(task.starter_code));
  }
  if (task.tests_visible) {
    prompt += "\n\nVisible tests:\n" +
      (typeof task.tests_visible === "string" ? task.tests_visible : JSON.stringify(task.tests_visible));
  }
  const messages = [
    { role: "system", content: system },
    { role: "user", content: prompt }
  ];

  async function runTool(name, args) {
    switch (name) {
      case "bash":
        return await exec(args.command, args.timeout || 60);
      case "read_file": {
        const text = await api.readFile(args.path);
        if (args.start_line || args.end_line) {
          const start = args.start_line || 1;
          return text.split("\n").slice(start - 1, args.end_line)
            .map((line, i) => `${start + i}: ${line}`).join("\n");
        }
        return text;
      }
      case "write_file":
        await api.writeFile(args.path, args.content);
        if (isLCB && /(^|\/)solution\.py$/.test(args.path)) savedCode = args.content;
        return "File written.";
      case "edit_file": {
        const text = await api.readFile(args.path);
        if (!args.old_text) throw new Error("old_text must be nonempty.");
        const pos = text.indexOf(args.old_text);
        if (pos < 0) throw new Error("old_text not found; read the current file.");
        if (text.indexOf(args.old_text, pos + 1) >= 0) {
          throw new Error("Ambiguous match; include more surrounding context.");
        }
        const updated = text.slice(0, pos) + args.new_text + text.slice(pos + args.old_text.length);
        await api.writeFile(args.path, updated);
        if (isLCB && /(^|\/)solution\.py$/.test(args.path)) savedCode = updated;
        return "Replacement applied.";
      }
      case "submit": {
        if (isLCB) {
          if (args.path) savedCode = await api.readFile(args.path);
          else if (typeof args.code === "string" && args.code.trim()) savedCode = args.code;
          if (!savedCode) throw new Error("Supply complete Python code or its file path.");
        }
        // One deliberate review, not an unbounded planning/review loop.
        if (!reviewed && maxCalls - calls >= 2 && remainingSeconds() > 45) {
          reviewed = true;
          let evidence = "";
          if (!isLCB) {
            evidence = clip(await exec("git diff --stat; git diff --check; git diff", 15), 22000);
          }
          return `Not submitted yet; no grading attempt used. Perform one adversarial final review now.
Check each requirement against the actual implementation. Identify the most plausible counterexample or regression, and run a focused check if useful.
${isLCB
  ? "Verify complexity, starter signature or I/O format, boundary cases, and whether the algorithm's invariant really holds. The submitted source has been saved."
  : "Check whether the patch restores the underlying invariant rather than masking a symptom. Check callers and neighboring types/edge cases. Do not speculate about API behavior that can be checked locally."}
If the solution is sound, call submit again immediately; do not change correct code just to satisfy this review.
${evidence}`;
        }
        submissions++;
        return await api.submit(isLCB ? savedCode : undefined);
      }
      default:
        throw new Error(`Unknown tool: ${name}`);
    }
  }

  while (!api.done && calls < maxCalls && remainingSeconds() > 8) {
    const left = maxCalls - calls;
    messages.push({
      role: "user",
      content: `[Resource status: ${left} model calls left, about ${Math.floor(remainingSeconds())} seconds left, ${submissions} submissions used.]` +
        (left <= 2 || remainingSeconds() < 45
          ? " Finish the best available solution now. Avoid broad exploration. Call submit; if this is the last call, include any needed file edits and submission in this response."
          : "")
    });

    let response;
    try {
      calls++;
      response = await api.generate(messages, tools, {
        max_tokens: 16000,
        reasoning_effort: "high"
      });
    } catch (error) {
      if (api.done) return;
      if (calls >= maxCalls || remainingSeconds() < 15) break;
      messages.push({
        role: "user",
        content: `The previous model request failed: ${String(error).slice(0, 1000)}. Continue from the current files.`
      });
      continue;
    }

    // Preserve the complete message, including provider reasoning metadata.
    messages.push(response);
    const toolCalls = (response.content || []).filter(block => block.type === "toolCall");
    if (!toolCalls.length) {
      if (isLCB) {
        const text = (response.content || [])
          .filter(block => block.type === "text").map(block => block.text).join("\n");
        const match = text.match(/```(?:python|py)?\s*\n([\s\S]*?)```/);
        if (match && match[1].trim()) savedCode = match[1];
      }
      messages.push({
        role: "user",
        content: "Continue using tools. A prose answer does not submit the task. Verify or finish your implementation, then call submit."
      });
      continue;
    }

    for (const call of toolCalls) {
      if (api.done) return;
      let result;
      let isError = false;
      try {
        let args = call.arguments || {};
        if (typeof args === "string") args = JSON.parse(args);
        result = await runTool(call.name, args);
      } catch (error) {
        result = `Tool error: ${String(error)}`;
        isError = true;
      }
      if (api.done) return;
      messages.push({
        role: "toolResult",
        toolCallId: call.id,
        toolName: call.name,
        content: [{ type: "text", text: clip(result) }],
        isError,
        timestamp: Date.now()
      });
    }
  }

  // Never lose an implemented solution merely because the agent used its last call.
  if (!api.done) {
    if (isLCB) {
      if (!savedCode) {
        try { savedCode = await api.readFile("solution.py"); } catch {}
      }
      if (savedCode) await api.submit(savedCode);
    } else {
      await api.submit();
    }
  }
}