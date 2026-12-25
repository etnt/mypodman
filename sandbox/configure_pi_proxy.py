#!/usr/bin/env python3
"""Merge sandbox proxy endpoints and Ollama models into pi's private config."""

import http.client
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any


def discover_ollama_models(base_url: str) -> list[dict[str, str]]:
    """Return the model IDs advertised by an Ollama OpenAI-compatible endpoint."""
    root_url = base_url.rstrip("/")
    if root_url.endswith("/v1"):
        root_url = root_url[:-3]
    with urllib.request.urlopen(root_url + "/api/tags", timeout=15) as response:
        payload = json.load(response)

    models = []
    for model in payload.get("models", []):
        name = model.get("name") or model.get("model")
        if isinstance(name, str) and name:
            models.append({"id": name})
    if not models:
        raise ValueError("Ollama returned no models")
    return models


def merge_model_metadata(
    existing_models: Any, discovered_models: list[dict[str, str]]
) -> list[dict[str, Any]]:
    """Keep pi metadata for models that are still installed on the host."""
    existing_by_id = {
        model.get("id"): model
        for model in existing_models
        if isinstance(model, dict) and isinstance(model.get("id"), str)
    } if isinstance(existing_models, list) else {}
    return [
        {**existing_by_id.get(model["id"], {}), **model}
        for model in discovered_models
    ]


def main() -> None:
    updates = {
        "openrouter": os.environ.get("SANDBOX_OPENROUTER_BASE_URL", ""),
        "openai": os.environ.get("SANDBOX_OPENAI_BASE_URL", ""),
    }
    updates = {name: url for name, url in updates.items() if url}
    ollama_url = os.environ.get("SANDBOX_OLLAMA_BASE_URL", "")
    if not updates and not ollama_url:
        return

    agent_dir = Path(os.environ["PI_CODING_AGENT_DIR"])
    agent_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = agent_dir / "models.json"
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    providers = config.setdefault("providers", {})
    for name, base_url in updates.items():
        providers.setdefault(name, {})["baseUrl"] = base_url

    if ollama_url:
        provider = providers.setdefault("ollama", {})
        try:
            discovered_models = discover_ollama_models(ollama_url)
        except (OSError, ValueError, http.client.HTTPException) as error:
            # Keep the last known models so a temporary host outage does not
            # prevent entry into the sandbox. Re-enter to retry discovery.
            print(f"Warning: could not discover Ollama models: {error}", file=sys.stderr)
        else:
            provider["models"] = merge_model_metadata(
                provider.get("models", []), discovered_models
            )
        provider.update({
            "baseUrl": ollama_url,
            "api": "openai-completions",
            "apiKey": "ollama",
        })

    temporary_path = path.with_suffix(".json.tmp")
    temporary_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    temporary_path.chmod(0o600)
    temporary_path.replace(path)
    path.chmod(0o600)


if __name__ == "__main__":
    main()
