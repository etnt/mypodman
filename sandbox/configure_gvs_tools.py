#!/usr/bin/env python3
"""Give every pi-gvs5h worker full tools and Pi 1.11 lifecycle handling."""

import argparse
import json
import os
from pathlib import Path


def replace_once(text: str, old: str, new: str, path: Path) -> str:
    """Replace one known source block, or accept an earlier identical patch."""
    if new in text:
        if text.count(new) != 1:
            raise RuntimeError(f"Expected one patched block in {path}: {new[:80]!r}")
        return text
    if old not in text:
        raise RuntimeError(f"The pi-gvs5h source changed in {path}: {old[:80]!r}")
    if text.count(old) != 1:
        raise RuntimeError(f"Expected one source block in {path}: {old[:80]!r}")
    return text.replace(old, new, 1)


def worker_replacements() -> list[tuple[str, str]]:
    return [
        (
            "  createAgentSession, DefaultResourceLoader, defineTool, getAgentDir, ModelRuntime, SessionManager,\n",
            "  createAgentSession, createMcpExtension, DefaultResourceLoader, defineTool, getAgentDir, ModelRuntime, SessionManager,\n",
        ),
        (
            '  plan: "Inspect the repository and propose a concise plan with 1-12 concrete tasks. Do not implement anything. Report summary and tasks.",',
            '  plan: "Inspect the repository and propose a concise plan with 1-12 concrete tasks. Report summary and tasks.",',
        ),
        (
            '  ideate: "Explore distinct approaches, risks and tradeoffs. Do not implement. Report curated notes that help subsequent workers choose an approach, and report tasks: the distinct approaches worth trying, which the manager folds into the task list.",',
            '  ideate: "Explore distinct approaches, risks and tradeoffs. Report curated notes that help subsequent workers choose an approach, and report tasks: the distinct approaches worth trying, which the manager folds into the task list.",',
        ),
        (
            " Report verdict=pass only if the goal is genuinely met, otherwise verdict=fail naming the specific gaps. Do not edit anything.\",",
            " Report verdict=pass only if the goal is genuinely met, otherwise verdict=fail naming the specific gaps.\",",
        ),
        (
            " what was changed, what demonstrably works, what is incomplete or risky, and the concrete next steps. Do not edit anything.\",",
            " what was changed, what demonstrably works, what is incomplete or risky, and the concrete next steps.\",",
        ),
        (
            "const editing: Role[] = [\"work\"];",
            "const salvaged: Role[] = [\"work\"];",
        ),
        (
            "      noPromptTemplates: true, noThemes: true,\n",
            "      noPromptTemplates: true, noThemes: true,\n"
            "      extensionFactories: [createMcpExtension()],\n",
        ),
        (
            "Always finish with gvs_report.",
            "Shell, file-write, and browser tools are available. Browser destinations are limited by the sandbox proxy. Always finish with gvs_report.",
        ),
        (
            "      tools: editing.includes(request.role)\n"
            "        ? [\"read\", \"grep\", \"find\", \"ls\", \"edit\", \"write\", process.platform === \"win32\" ? \"powershell\" : \"bash\", \"gvs_report\"]\n"
            "        : [\"read\", \"grep\", \"find\", \"ls\", \"gvs_report\"],\n",
            "      tools: [\n"
            "        \"read\", \"grep\", \"find\", \"ls\", \"edit\", \"write\",\n"
            "        process.platform === \"win32\" ? \"powershell\" : \"bash\",\n"
            "        \"gvs_report\", \"mcp__chrome__*\",\n"
            "      ],\n",
        ),
        (
            "    });\n    // Sequential tools guarantee reporting cannot race a still-running edit.",
            "    });\n"
            "    await session.bindExtensions({});\n"
            "    // Sequential tools guarantee reporting cannot race a still-running edit.",
        ),
        (
            "    const before = session.agent.beforeToolCall;\n"
            "    session.agent.beforeToolCall = async (call) => {\n"
            "      if (report) return { block: true, reason: \"Assignment already reported\", terminate: true };\n"
            "      return before?.(call);\n"
            "    };\n",
            "    const before = session.agent.beforeToolCall;\n"
            "    session.agent.beforeToolCall = async (call, signal) => {\n"
            "      if (report) return { block: true, reason: \"Assignment already reported\", terminate: true };\n"
            "      return before?.(call, signal);\n"
            "    };\n"
            "    // Pi 1.11 ends a batch only when every result requests termination.\n"
            "    const after = session.agent.afterToolCall;\n"
            "    session.agent.afterToolCall = async (call, signal) => {\n"
            "      const result = await after?.(call, signal);\n"
            "      const hasReport = call.assistantMessage.content.some(part =>\n"
            "        part.type === \"toolCall\" && part.name === \"gvs_report\");\n"
            "      if (report || (hasReport && call.toolCall.name !== \"gvs_report\")) {\n"
            "        return { ...result, terminate: true };\n"
            "      }\n"
            "      return result;\n"
            "    };\n",
        ),
        (
            "    session.agent.shouldStopAfterTurn = async () => {\n"
            "      if (report) return true;\n"
            "      turns++;\n"
            "      if (turns >= maxWorkerTurns || spent >= maxWorkerTokens) { exhausted = true; return true; }\n"
            "      // Warn before the bound so the work reaches disk and the ledger instead of being cut off.\n"
            "      if (!warned && (turns >= maxWorkerTurns * 0.75 || spent >= maxWorkerTokens * 0.75)) {\n"
            "        warned = true;\n"
            "        session.agent.steer({\n"
            "          role: \"user\", timestamp: Date.now(),\n"
            "          content: `Budget notice: ${maxWorkerTurns - turns} turns remain in this assignment. Stop exploring, write what you have to disk, and call gvs_report now.`,\n"
            "        });\n"
            "      }\n"
            "      return false;\n"
            "    };\n",
            "    const finishTurn = session.agent.finishTurn;\n"
            "    session.agent.finishTurn = async (turn, signal) => {\n"
            "      const previous = await finishTurn?.(turn, signal);\n"
            "      if (previous?.action === \"end\") return previous;\n"
            "      if (report) return { action: \"end\" };\n"
            "      turns++;\n"
            "      if (turns >= maxWorkerTurns || spent >= maxWorkerTokens) {\n"
            "        exhausted = true;\n"
            "        return { action: \"end\" };\n"
            "      }\n"
            "      // Warn before the bound so the work reaches disk and the ledger instead of being cut off.\n"
            "      if (!warned && (turns >= maxWorkerTurns * 0.75 || spent >= maxWorkerTokens * 0.75)) {\n"
            "        warned = true;\n"
            "        session.agent.steer({\n"
            "          role: \"user\", timestamp: Date.now(),\n"
            "          content: `Budget notice: ${maxWorkerTurns - turns} turns remain in this assignment. Stop exploring, write what you have to disk, and call gvs_report now.`,\n"
            "        });\n"
            "      }\n"
            "      if (previous?.action === \"continue\") return previous;\n"
            "      return undefined;\n"
            "    };\n",
        ),
        (
            "      // Only an editing worker leaves usable state behind; the other roles produce nothing to salvage.\n"
            "      if (!editing.includes(request.role))",
            "      // Only work assignments receive a partial-attempt summary; other roles can be retried.\n"
            "      if (!salvaged.includes(request.role))",
        ),
        (
            "      session.dispose();\n",
            "      try {\n"
            "        await session.extensionRunner.emit({ type: \"session_shutdown\", reason: \"quit\" });\n"
            "      } finally {\n"
            "        session.dispose();\n"
            "      }\n",
        ),
    ]


def patch_worker(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for old, new in worker_replacements():
        text = replace_once(text, old, new, path)
    temporary_path = path.with_suffix(".ts.tmp")
    temporary_path.write_text(text, encoding="utf-8")
    temporary_path.replace(path)


def patch_types(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    text = replace_once(
        text,
        "Independent read-only review of the goal before completion is claimed.",
        "Independent review of the goal before completion is claimed.",
        path,
    )
    temporary_path = path.with_suffix(".ts.tmp")
    temporary_path.write_text(text, encoding="utf-8")
    temporary_path.replace(path)


def sdk_test_replacements() -> list[tuple[str, str]]:
    return [
        (
            'import { defaults } from "../src/config.ts";\n',
            'import { defaults } from "../src/config.ts";\n\n'
            "const systemText = (context: Context) => context.systemPrompt ?? context.messages\n"
            '  .filter(message => message.role === "system")\n'
            "  .map(message => JSON.stringify(message))\n"
            '  .join("\\n");\n',
        ),
        (
            "    streamSimple: (model, context) => {\n"
            "      contexts.push({ systemPrompt: context.systemPrompt, messages: structuredClone(context.messages),\n"
            "        tools: context.tools?.map(t => ({ name: t.name, description: t.description, parameters: t.parameters })) });\n",
            "    streamSimple: (model, context) => {\n"
            "      contexts.push({ systemPrompt: systemText(context), messages: structuredClone(context.messages),\n"
            '        tools: context.messages.flatMap(message => message.role === "system" ? message.toolsAdded ?? [] : [])\n'
            "          .map(t => ({ name: t.name, description: t.description, parameters: t.parameters })) });\n",
        ),
        (
            "    streamSimple: (model, context, options) => {\n"
            "      contexts.push({ systemPrompt: context.systemPrompt, messages: structuredClone(context.messages) });\n",
            "    streamSimple: (model, context, options) => {\n"
            "      contexts.push({ systemPrompt: systemText(context), messages: structuredClone(context.messages) });\n",
        ),
        (
            '  assert.ok(contexts.every(c => c.messages.length === 1), "fresh history for each role");\n',
            '  assert.ok(contexts.every(c => c.messages.filter(m => m.role === "user").length === 1 && !c.messages.some(m => m.role === "assistant" || m.role === "toolResult")), "fresh history for each role");\n',
        ),
        (
            '  assert.ok(!contexts[0].tools?.some(t => t.name === "write"));\n'
            '  assert.ok(contexts[1].tools?.some(t => t.name === "write"));\n',
            '  assert.ok(contexts.every(c => c.tools?.some(t => t.name === "write")));\n'
            '  assert.ok(contexts.every(c => c.tools?.some(t => t.name === "bash")));\n',
        ),
        (
            '      const summarizing = context.systemPrompt?.includes("cut off") === true;\n',
            '      const summarizing = systemText(context).includes("cut off");\n',
        ),
    ]


def patch_sdk_test(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for old, new in sdk_test_replacements():
        text = replace_once(text, old, new, path)
    temporary_path = path.with_suffix(".ts.tmp")
    temporary_path.write_text(text, encoding="utf-8")
    temporary_path.replace(path)


def patch_readme(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    replacements = [
        ("a fresh reviewer with read-only tools inspects", "a fresh reviewer inspects"),
        ("A run that stops without a verified completion ends with a read-only handoff:", "A run that stops without a verified completion ends with a handoff:"),
        ("Other roles have nothing to salvage, so they fail and are retried instead.", "Other roles are retried instead. Inspect any files that they changed."),
        ("| plan | read-only |", "| plan | full tools |"),
        ("| ideate | read-only |", "| ideate | full tools |"),
        ("| manage | read-only |", "| manage | full tools |"),
        ("| work | editing |", "| work | full tools |"),
        ("| review | read-only |", "| review | full tools |"),
        ("| finalize | read-only |", "| finalize | full tools |"),
        (
            "Planners, managers, reviewers and the finalizer have file-reading/search tools; editing workers also get edit/write and Bash or PowerShell.",
            "Every role has file-reading/search, edit/write, Bash or PowerShell, and browser tools. The sandbox proxy limits browser destinations.",
        ),
    ]
    for old, new in replacements:
        text = replace_once(text, old, new, path)
    temporary_path = path.with_suffix(".md.tmp")
    temporary_path.write_text(text, encoding="utf-8")
    temporary_path.replace(path)


def find_packages(agent_dir: Path) -> list[Path]:
    packages = []
    for manifest in agent_dir.rglob("package.json"):
        if ".git" in manifest.parts:
            continue
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        package_dir = manifest.parent
        if payload.get("name") == "pi-gvs5h" and (package_dir / "src/pi-worker.ts").is_file():
            packages.append(package_dir)
    return sorted(packages)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-package", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(os.environ.get("PI_CODING_AGENT_DIR", "/var/lib/sandbox/pi-agent"))
    packages = find_packages(agent_dir) if agent_dir.is_dir() else []
    if not packages:
        message = f"No pi-gvs5h package found under {agent_dir}"
        if args.require_package:
            raise RuntimeError(message)
        print(message + "; no worker changes applied")
        return
    for package_dir in packages:
        patch_worker(package_dir / "src/pi-worker.ts")
        patch_types(package_dir / "src/types.ts")
        readme = package_dir / "README.md"
        if readme.is_file():
            patch_readme(readme)
        sdk_test = package_dir / "test/sdk.test.ts"
        if sdk_test.is_file():
            patch_sdk_test(sdk_test)
        print(f"Enabled full tools and Pi 1.11 lifecycle handling for pi-gvs5h in {package_dir}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(
            f"configure_gvs_tools.py: {error}\n"
            "Restore a compatible pi-gvs5h revision. See the recovery steps in "
            "sandbox/README.md. Do not disable the patch."
        ) from None
