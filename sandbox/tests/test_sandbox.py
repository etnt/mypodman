import importlib.util
import io
import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


SANDBOX_DIR = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


configure_pi_proxy = load_module(
    "configure_pi_proxy", SANDBOX_DIR / "configure_pi_proxy.py"
)
credential_proxy = load_module(
    "credential_proxy", SANDBOX_DIR / "credential-proxy" / "credential_proxy.py"
)


class ConfigurePiProxyTests(unittest.TestCase):
    def test_discovers_ollama_models(self):
        payload = io.BytesIO(
            b'{"models":[{"name":"qwen:latest"},{"model":"gemma:latest"}]}'
        )
        with mock.patch.object(
            configure_pi_proxy.urllib.request, "urlopen", return_value=payload
        ) as urlopen:
            models = configure_pi_proxy.discover_ollama_models(
                "http://containers.internal:11434/v1"
            )

        self.assertEqual(models, [{"id": "qwen:latest"}, {"id": "gemma:latest"}])
        urlopen.assert_called_once_with(
            "http://containers.internal:11434/api/tags", timeout=15
        )

    def test_main_merges_endpoints_and_preserves_model_metadata(self):
        with tempfile.TemporaryDirectory() as agent_dir:
            path = Path(agent_dir) / "models.json"
            path.write_text(
                json.dumps(
                    {
                        "providers": {
                            "ollama": {
                                "models": [
                                    {"id": "qwen:latest", "reasoning": True}
                                ]
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            environment = {
                "PI_CODING_AGENT_DIR": agent_dir,
                "SANDBOX_OLLAMA_BASE_URL": "http://containers.internal:11434/v1",
                "SANDBOX_OPENROUTER_BASE_URL": "http://127.0.0.1:8765/openrouter/api/v1",
            }
            with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(
                configure_pi_proxy,
                "discover_ollama_models",
                return_value=[{"id": "qwen:latest"}, {"id": "gemma:latest"}],
            ):
                configure_pi_proxy.main()

            config = json.loads(path.read_text(encoding="utf-8"))
            ollama = config["providers"]["ollama"]
            self.assertEqual(ollama["baseUrl"], environment["SANDBOX_OLLAMA_BASE_URL"])
            self.assertEqual(ollama["api"], "openai-completions")
            self.assertEqual(ollama["apiKey"], "ollama")
            self.assertEqual(
                ollama["models"],
                [
                    {"id": "qwen:latest", "reasoning": True},
                    {"id": "gemma:latest"},
                ],
            )
            self.assertEqual(
                config["providers"]["openrouter"]["baseUrl"],
                environment["SANDBOX_OPENROUTER_BASE_URL"],
            )
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_ollama_outage_keeps_last_known_models(self):
        with tempfile.TemporaryDirectory() as agent_dir:
            path = Path(agent_dir) / "models.json"
            path.write_text(
                json.dumps(
                    {"providers": {"ollama": {"models": [{"id": "qwen:latest"}]}}}
                ),
                encoding="utf-8",
            )
            environment = {
                "PI_CODING_AGENT_DIR": agent_dir,
                "SANDBOX_OLLAMA_BASE_URL": "http://containers.internal:11434/v1",
            }
            with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(
                configure_pi_proxy,
                "discover_ollama_models",
                side_effect=OSError("host unavailable"),
            ):
                configure_pi_proxy.main()

            config = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                config["providers"]["ollama"]["models"], [{"id": "qwen:latest"}]
            )


class UpstreamHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def handle_request(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        self.server.requests.append(
            (self.command, self.path, body, self.headers.get("Authorization"))
        )
        payload = json.dumps({"path": self.path, "body": body.decode()}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = handle_request
    do_POST = handle_request

    def log_message(self, format_string, *args):
        pass


class OllamaProxyTests(unittest.TestCase):
    def setUp(self):
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
        self.upstream.requests = []
        self.upstream_thread = threading.Thread(
            target=self.upstream.serve_forever, daemon=True
        )
        self.upstream_thread.start()

        self.temp_dir = tempfile.TemporaryDirectory()
        socket_path = str(Path(self.temp_dir.name) / "proxy.sock")
        self.proxy = credential_proxy.UnixCredentialProxyServer(
            socket_path, keys={}, sentinel="test-token"
        )
        self.socket_path = socket_path
        self.proxy_thread = threading.Thread(target=self.proxy.serve_forever, daemon=True)
        self.proxy_thread.start()

        self.original_ollama = credential_proxy.PROVIDERS["ollama"].copy()
        credential_proxy.PROVIDERS["ollama"].update(
            upstream_host="127.0.0.1", upstream_port=self.upstream.server_port
        )

    def tearDown(self):
        credential_proxy.PROVIDERS["ollama"].clear()
        credential_proxy.PROVIDERS["ollama"].update(self.original_ollama)
        self.proxy.shutdown()
        self.proxy.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.proxy_thread.join(timeout=2)
        self.upstream_thread.join(timeout=2)
        self.temp_dir.cleanup()

    def request(self, request: bytes) -> bytes:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(3)
            client.connect(self.socket_path)
            client.sendall(request)
            response = b""
            while True:
                chunk = client.recv(65536)
                if not chunk:
                    return response
                response += chunk

    def test_get_forwards_to_fixed_ollama_upstream_without_a_credential(self):
        response = self.request(
            b"GET /api/tags HTTP/1.0\r\n"
            b"Host: containers.internal:11434\r\n\r\n"
        )

        self.assertTrue(response.startswith(b"HTTP/1.0 200"))
        payload = json.loads(response.split(b"\r\n\r\n", 1)[1])
        self.assertEqual(payload["path"], "/api/tags")
        self.assertEqual(
            self.upstream.requests, [("GET", "/api/tags", b"", None)]
        )

    def test_post_forwards_body_and_strips_dummy_authorization(self):
        body = b'{"model":"qwen:latest"}'
        response = self.request(
            b"POST /v1/chat/completions HTTP/1.0\r\n"
            b"Host: containers.internal:11434\r\n"
            b"Content-Type: application/json\r\n"
            b"Authorization: Bearer ollama\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body
        )

        self.assertTrue(response.startswith(b"HTTP/1.0 200"))
        self.assertEqual(
            self.upstream.requests,
            [("POST", "/v1/chat/completions", body, None)],
        )

    def test_rejects_other_paths_hosts_and_ports(self):
        requests = [
            b"GET /api/pull HTTP/1.0\r\nHost: containers.internal:11434\r\n\r\n",
            b"GET /api/tags HTTP/1.0\r\nHost: containers.internal:9999\r\n\r\n",
            b"GET /api/tags HTTP/1.0\r\nHost: example.com\r\n\r\n",
        ]
        for request in requests:
            with self.subTest(request=request):
                response = self.request(request)
                self.assertTrue(response.startswith(b"HTTP/1.0 404"))
        self.assertEqual(self.upstream.requests, [])

    def test_existing_provider_routes_still_require_the_sandbox_token(self):
        response = self.request(
            b"GET /openrouter/api/v1/models HTTP/1.0\r\n"
            b"Host: 127.0.0.1:8765\r\n\r\n"
        )

        self.assertTrue(response.startswith(b"HTTP/1.0 401"))
        self.assertEqual(self.upstream.requests, [])


class ConnectAllowlistTests(unittest.TestCase):
    def make_handler(self, target: str):
        handler = object.__new__(credential_proxy.CredentialProxyHandler)
        handler.path = target
        handler.send_response = mock.Mock()
        handler.send_error = mock.Mock()
        handler.end_headers = mock.Mock()
        handler._tunnel = mock.Mock()
        return handler

    def test_google_search_hosts_are_allowed(self):
        for host in ("google.com", "www.google.com"):
            with self.subTest(host=host):
                handler = self.make_handler(f"{host}:443")
                upstream = mock.Mock()
                with mock.patch.object(
                    credential_proxy.socket,
                    "create_connection",
                    return_value=upstream,
                ) as create_connection:
                    handler.do_CONNECT()

                create_connection.assert_called_once_with(
                    (host, 443),
                    timeout=credential_proxy.CONNECT_TIMEOUT_SECONDS,
                )
                handler.send_response.assert_called_once_with(
                    200, "Connection Established"
                )
                handler.end_headers.assert_called_once_with()
                handler._tunnel.assert_called_once_with(upstream)

    def test_connect_rejects_other_hosts_and_ports(self):
        for target in ("example.com:443", "www.google.com:22"):
            with self.subTest(target=target):
                handler = self.make_handler(target)
                with mock.patch.object(
                    credential_proxy.socket, "create_connection"
                ) as create_connection:
                    handler.do_CONNECT()

                handler.send_error.assert_called_once_with(
                    403, "Destination is not allowed"
                )
                create_connection.assert_not_called()
                handler._tunnel.assert_not_called()


if __name__ == "__main__":
    unittest.main()
