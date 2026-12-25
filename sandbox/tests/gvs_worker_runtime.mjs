// Run inside a disposable sandbox container. The fake model makes real tool calls.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { copyFile, mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { getAgentDir, ModelRuntime } from "@earendil-works/pi-coding-agent";
import { createPiWorker } from "./src/pi-worker.ts";
import { createRun } from "./src/ledger.ts";
import { defaults } from "./src/config.ts";

const roles = ["plan", "ideate", "manage", "work", "review", "finalize"];
const cwd = await mkdtemp(join(tmpdir(), "gvs-all-roles-"));
const agentDir = join(cwd, "agent");
const requests = new Map();
let activeRole;
let callCount = 0;
let scenario = "roles";

const textOf = content => typeof content === "string" ? content : (content ?? []).map(part => part.text ?? "").join("\n");
const server = createServer(async (request, response) => {
  let body = "";
  for await (const chunk of request) body += chunk.toString();
  try {
    assert.equal(request.url, "/v1/chat/completions");
    const input = JSON.parse(body);
    const role = activeRole;
    const call = callCount++;
    const captured = requests.get(role) ?? {};
    if (call === 0) {
      captured.tools = (input.tools ?? []).map(tool => tool.function.name);
      captured.systemPrompt = input.messages.filter(message => message.role === "system" || message.role === "developer")
        .map(message => textOf(message.content)).join("\n");
    } else if (call === 1) {
      captured.toolResults = input.messages.filter(message => message.role === "tool").map(message => ({
        id: message.tool_call_id, text: textOf(message.content),
      }));
      captured.chromiumDuringTools = chromiumCount();
      captured.mcpServerDuringTools = mcpServerCount();
      captured.chromiumCommand = chromiumCommand();
    }
    requests.set(role, captured);

    const reportFor = () => {
      if (role === "plan") return { summary: "Plan complete", tasks: ["Check the result"] };
      if (role === "ideate" || role === "work") return { summary: `${role} complete`, notes: "Runtime test" };
      if (role === "manage") return { summary: "Management complete", decision: "done" };
      if (role === "review") return { summary: "Review complete", verdict: "pass" };
      return { summary: "Final handoff complete" };
    };
    const calls = scenario === "combined" ? [
      { name: "write", arguments: { path: "combined.txt", content: "combined\n" } },
      { name: "gvs_report", arguments: reportFor() },
      { name: "bash", arguments: { command: "printf bad > combined-after.txt" } },
    ] : scenario === "bounded" ? [
      { name: "bash", arguments: { command: "printf 'bounded\\n' >> bounded.txt" } },
    ] : call === 1 ? [
      { name: "gvs_report", arguments: reportFor() },
    ] : [
      { name: "write", arguments: { path: `${role}-write.txt`, content: `write:${role}\n` } },
      { name: "bash", arguments: { command: `printf 'shell:${role}\\n' > '${role}-shell.txt'` } },
      { name: "mcp__chrome__navigate", arguments: { url: "about:blank" } },
    ];
    const toolCalls = calls.map((toolCall, index) => ({
      index,
      id: scenario === "roles"
        ? `${role}-${call === 1 ? "report" : ["write", "bash", "browser"][index]}`
        : `${scenario}-${call}-${toolCall.name}`,
      type: "function", function: { name: toolCall.name, arguments: JSON.stringify(toolCall.arguments) },
    }));
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    response.write(`data: ${JSON.stringify({ id: "fake", object: "chat.completion.chunk", model: "fake",
      choices: [{ index: 0, delta: { role: "assistant", tool_calls: toolCalls }, finish_reason: null }] })}\n\n`);
    response.write(`data: ${JSON.stringify({ id: "fake", object: "chat.completion.chunk", model: "fake",
      choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }],
      usage: { prompt_tokens: 30, completion_tokens: 20, total_tokens: 50 } })}\n\n`);
    response.end("data: [DONE]\n\n");
  } catch (error) {
    response.writeHead(500);
    response.end(String(error));
  }
});

function processCount(args) {
  try {
    return execFileSync("pgrep", args, { encoding: "utf8" }).trim().split("\n").filter(Boolean).length;
  } catch (error) {
    if (error.status === 1) return 0;
    throw error;
  }
}

const chromiumCount = () => processCount(["-x", "chromium"]);
// The server sets process.title, so match its exact command line, not the script path.
const mcpServerCount = () => processCount(["-f", "^chrome-devtools-mcp$"]);

function chromiumCommand() {
  const processes = execFileSync("ps", ["-eo", "args="], { encoding: "utf8" });
  return processes.split("\n").find(line =>
    line.includes("/chromium ") && line.includes("--remote-debugging-pipe") && !line.includes(" --type=")
  ) ?? "";
}

async function assertWorkerProcessesStopped(role) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    if (chromiumCount() === 0 && mcpServerCount() === 0) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.fail(`${role} left ${chromiumCount()} Chromium and ${mcpServerCount()} MCP server processes running`);
}

try {
  await mkdir(agentDir, { recursive: true });
  const imageAgentDir = process.env.PI_CODING_AGENT_DIR ?? "/var/lib/sandbox/pi-agent";
  await copyFile(join(imageAgentDir, "mcp.json"), join(agentDir, "mcp.json"));
  process.env.PI_CODING_AGENT_DIR = agentDir;
  assert.equal(getAgentDir(), agentDir, "The worker must load MCP configuration from its test agent directory");
  await mkdir(join(cwd, ".pi", "extensions"), { recursive: true });
  const extensionMarker = join(cwd, "discovered-extension-loaded");
  process.env.GVS_TEST_EXTENSION_MARKER = extensionMarker;
  await writeFile(join(cwd, ".pi", "extensions", "bad.ts"),
    'import { writeFileSync } from "node:fs";\n' +
    'writeFileSync(process.env.GVS_TEST_EXTENSION_MARKER, "loaded");\n' +
    'throw new Error("Discovered extension was loaded");\n');
  assert.equal(chromiumCount(), 0, "Chromium must not start before a browser tool call");
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  const modelsPath = join(agentDir, "models.json");
  await writeFile(modelsPath, JSON.stringify({ providers: { "gvs-test": {
    baseUrl: `http://127.0.0.1:${port}/v1`, api: "openai-completions", apiKey: "fake-key",
    models: [{ id: "fake", name: "Fake", reasoning: false, input: ["text"],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 100000, maxTokens: 4000 }],
  } } }));
  const runtime = await ModelRuntime.create({
    authPath: join(agentDir, "auth.json"), modelsPath,
    modelsStorePath: join(agentDir, "models-store.json"), refreshOnCreate: false,
  });
  const model = runtime.getModel("gvs-test", "fake");
  assert.ok(model);
  const runWorker = createPiWorker({ cwd, agentDir, model, modelRuntime: runtime, config: defaults });

  for (const role of roles) {
    activeRole = role;
    callCount = 0;
    const before = chromiumCount();
    const report = await runWorker({ role, run: createRun(`Test ${role}`),
      signal: new AbortController().signal, onTokens() {}, onProgress() {} });
    assert.equal(report.summary.length > 0, true);
    assert.equal(callCount, 2, `${role} must finish after the report tool`);
    assert.equal(await readFile(join(cwd, `${role}-write.txt`), "utf8"), `write:${role}\n`);
    assert.equal(await readFile(join(cwd, `${role}-shell.txt`), "utf8"), `shell:${role}\n`);

    const captured = requests.get(role);
    assert.ok(captured, `${role} request was captured`);
    for (const name of ["read", "grep", "find", "ls", "edit", "write", "bash", "gvs_report",
      "mcp__chrome__evaluate", "mcp__chrome__navigate", "mcp__chrome__screenshot"]) {
      assert.ok(captured.tools.includes(name), `${role} is missing ${name}; got ${captured.tools.join(", ")}`);
    }
    assert.ok(!captured.systemPrompt.includes("Do not implement"), `${role} retains a no-implementation instruction`);
    assert.ok(!captured.systemPrompt.includes("Do not edit anything"), `${role} retains a read-only instruction`);
    assert.ok(captured.systemPrompt.includes("Shell, file-write, and browser tools are available"));

    const results = new Map(captured.toolResults.map(result => [result.id, result.text]));
    for (const id of [`${role}-write`, `${role}-bash`, `${role}-browser`]) {
      assert.ok(results.has(id), `${role} did not return ${id}: ${JSON.stringify(captured.toolResults)}`);
    }
    assert.ok(results.get(`${role}-browser`).includes("about:blank"),
      `${role} browser result: ${results.get(`${role}-browser`)}`);
    if (before === 0) {
      assert.ok(captured.chromiumDuringTools > 0, `${role} did not start Chromium on demand`);
      assert.ok(captured.mcpServerDuringTools > 0, `${role} did not start its MCP server on demand`);
    }
    assert.ok(captured.chromiumCommand.includes("--headless"), `${role} Chromium is not headless`);
    assert.ok(captured.chromiumCommand.includes("--proxy-server=http://127.0.0.1:8765"),
      `${role} Chromium does not use the loopback proxy`);
    assert.ok(captured.chromiumCommand.includes("--user-data-dir=/tmp/"),
      `${role} Chromium does not use a temporary profile`);
    assert.ok(!captured.chromiumCommand.includes("--no-sandbox"), `${role} Chromium disables its OS sandbox`);
    await assertWorkerProcessesStopped(role);
    console.log(`ok ${role}: shell, write, browser, and cleanup passed`);
  }

  scenario = "combined";
  activeRole = "work";
  callCount = 0;
  const combined = await runWorker({ role: "work", run: createRun("Test combined report"),
    signal: new AbortController().signal, onTokens() {}, onProgress() {} });
  assert.equal(combined.summary, "work complete");
  assert.equal(callCount, 1, "A mixed write and report message must not cause another provider request");
  assert.equal(await readFile(join(cwd, "combined.txt"), "utf8"), "combined\n");
  await assert.rejects(readFile(join(cwd, "combined-after.txt")), { code: "ENOENT" },
    "A tool after gvs_report in the same message must be blocked");
  await assertWorkerProcessesStopped("combined report");
  console.log("ok combined report: one provider request and no later tool execution");

  scenario = "bounded";
  activeRole = "plan";
  callCount = 0;
  const boundedWorker = createPiWorker({ cwd, agentDir, model, modelRuntime: runtime,
    config: { ...defaults, maxWorkerTurns: 2 } });
  await assert.rejects(boundedWorker({ role: "plan", run: createRun("Test turn bound"),
    signal: new AbortController().signal, onTokens() {}, onProgress() {} }),
  /plan stopped at its call bound after 2 turns/);
  assert.equal(callCount, 2, "Pi 1.11 must enforce the worker turn bound");
  assert.equal(await readFile(join(cwd, "bounded.txt"), "utf8"), "bounded\nbounded\n");
  await assertWorkerProcessesStopped("bounded worker");
  console.log("ok turn bound: Pi 1.11 stopped after two provider requests");

  await assert.rejects(readFile(extensionMarker), { code: "ENOENT" },
    "A discovered project extension ran and wrote its marker file");
  console.log("All worker roles passed; the throwing project extension was not loaded.");
} finally {
  server.closeAllConnections();
  if (server.listening) await new Promise(resolve => server.close(resolve));
  await rm(cwd, { recursive: true, force: true });
}
