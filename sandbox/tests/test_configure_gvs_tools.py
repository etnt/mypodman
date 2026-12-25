import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SANDBOX_DIR = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "configure_gvs_tools", SANDBOX_DIR / "configure_gvs_tools.py"
)
configure_gvs_tools = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(configure_gvs_tools)


class ConfigureGvsToolsTests(unittest.TestCase):
    def original_worker_source(self) -> str:
        return "\n".join(
            old for old, _new in configure_gvs_tools.worker_replacements()
        )

    def test_worker_patch_is_idempotent_and_cleans_up_mcp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "pi-worker.ts"
            path.write_text(self.original_worker_source(), encoding="utf-8")

            configure_gvs_tools.patch_worker(path)
            patched = path.read_text(encoding="utf-8")
            configure_gvs_tools.patch_worker(path)

            self.assertEqual(path.read_text(encoding="utf-8"), patched)
            self.assertIn("createMcpExtension", patched)
            self.assertIn("extensionFactories: [createMcpExtension()]", patched)
            self.assertIn("await session.bindExtensions({});", patched)
            self.assertIn('"mcp__chrome__*"', patched)
            self.assertIn('type: "session_shutdown", reason: "quit"', patched)
            self.assertIn("session.agent.finishTurn = async", patched)
            self.assertIn("session.agent.afterToolCall = async", patched)
            self.assertNotIn("shouldStopAfterTurn", patched)
            self.assertNotIn("Do not implement", patched)
            self.assertNotIn("Do not edit anything", patched)
            self.assertNotIn("const editing:", patched)

    def test_sdk_test_patch_is_idempotent_and_uses_pi_111_context(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "sdk.test.ts"
            path.write_text(
                "\n".join(
                    old for old, _new in configure_gvs_tools.sdk_test_replacements()
                ),
                encoding="utf-8",
            )

            configure_gvs_tools.patch_sdk_test(path)
            patched = path.read_text(encoding="utf-8")
            configure_gvs_tools.patch_sdk_test(path)

            self.assertEqual(path.read_text(encoding="utf-8"), patched)
            self.assertIn("const systemText =", patched)
            self.assertIn("message.toolsAdded ?? []", patched)
            self.assertIn('c.tools?.some(t => t.name === "write")', patched)
            self.assertIn('c.tools?.some(t => t.name === "bash")', patched)
            self.assertNotIn("context.tools?.map", patched)
            self.assertNotIn("!contexts[0].tools", patched)

    def test_worker_patch_rejects_source_drift(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "pi-worker.ts"
            path.write_text("export const unrelated = true;\n", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "source changed"):
                configure_gvs_tools.patch_worker(path)

    def test_command_reports_drift_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "package"
            (package / "src").mkdir(parents=True)
            (package / "package.json").write_text(
                json.dumps({"name": "pi-gvs5h"}), encoding="utf-8"
            )
            (package / "src" / "pi-worker.ts").write_text(
                "export const drifted = true;\n", encoding="utf-8"
            )
            environment = dict(os.environ, PI_CODING_AGENT_DIR=str(root))

            result = subprocess.run(
                [
                    sys.executable,
                    str(SANDBOX_DIR / "configure_gvs_tools.py"),
                    "--require-package",
                ],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 1)
            self.assertIn("source changed", result.stderr)
            self.assertIn("Restore a compatible pi-gvs5h revision", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_worker_patch_rejects_duplicate_anchors(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "pi-worker.ts"
            source = self.original_worker_source()
            path.write_text(source + "\n" + source, encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "Expected one source block"):
                configure_gvs_tools.patch_worker(path)

    def test_package_discovery_skips_invalid_and_git_manifests(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "git" / "example" / "pi-gvs5h"
            (package / "src").mkdir(parents=True)
            (package / "package.json").write_text(
                json.dumps({"name": "pi-gvs5h"}), encoding="utf-8"
            )
            (package / "src" / "pi-worker.ts").write_text(
                "worker", encoding="utf-8"
            )
            (root / "invalid").mkdir()
            (root / "invalid" / "package.json").write_text(
                "not json", encoding="utf-8"
            )
            git_package = root / ".git" / "pi-gvs5h"
            (git_package / "src").mkdir(parents=True)
            (git_package / "package.json").write_text(
                json.dumps({"name": "pi-gvs5h"}), encoding="utf-8"
            )
            (git_package / "src" / "pi-worker.ts").write_text(
                "worker", encoding="utf-8"
            )

            self.assertEqual(configure_gvs_tools.find_packages(root), [package])


class PiMcpConfigTests(unittest.TestCase):
    def test_chrome_server_uses_the_restricted_on_demand_configuration(self):
        config = json.loads(
            (SANDBOX_DIR / "pi-mcp.json").read_text(encoding="utf-8")
        )
        server = config["mcpServers"]["chrome"]
        args = server["args"]

        self.assertEqual(server["command"], "/usr/local/bin/node")
        self.assertEqual(server["exposure"], "direct")
        for option in (
            "--executablePath=/usr/bin/chromium",
            "--headless",
            "--isolated",
            "--proxyServer=http://127.0.0.1:8765",
            "--slim",
            "--no-file-navigations",
            "--no-usage-statistics",
            "--idleTimeout=10m",
        ):
            self.assertIn(option, args)
        self.assertNotIn("--no-sandbox", args)


if __name__ == "__main__":
    unittest.main()
