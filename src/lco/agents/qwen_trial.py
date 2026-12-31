"""Two local LCO agents with verified data handoff, no external actions."""

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from lco.agents.demos import ensure_research_agents
from lco.agents.registry import AgentRegistry
from lco.ai.provider import (
    OllamaProvider,
    OllamaProviderConfig,
    ProviderUnavailableError,
)

MODEL = "qwen3:8b"
ENDPOINT = "http://127.0.0.1:11434"


def local_file():
    root = Path(
        os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models"
    ).resolve()
    manifest = root / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "8b"
    layers = json.loads(manifest.read_bytes())["layers"]
    layer = next(
        item
        for item in layers
        if item["mediaType"] == "application/vnd.ollama.image.model"
    )
    name = layer["digest"]
    path = (root / "blobs" / name.replace(":", "-")).resolve()
    path.relative_to(root / "blobs")
    with path.open("rb") as stream:
        if stream.read(4) != b"GGUF" or path.stat().st_size != layer["size"]:
            raise ValueError("File Qwen incompleto")
        stream.seek(0)
        if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != name:
            raise ValueError("Impronta modello non valida")
    return path


def infer_engine(require_ollama=False):
    probe = OllamaProvider(
        OllamaProviderConfig(ENDPOINT, MODEL, timeout_seconds=2, retries=0)
    )
    try:
        available = MODEL in probe.models()
    except ProviderUnavailableError:
        available = False
    if available:
        provider = OllamaProvider(
            OllamaProviderConfig(ENDPOINT, MODEL, timeout_seconds=90, retries=0)
        )

        def generate(prompt):
            answer = provider.generate_structured(
                prompt, {"num_predict": 128, "temperature": 0, "num_ctx": 2048}
            )
            return answer, provider.last_telemetry.eval_count

        return "Ollama", generate
    if require_ollama:
        raise RuntimeError("Ollama locale non raggiungibile o qwen3:8b assente")
    from llama_cpp import Llama

    llm = Llama(
        model_path=str(local_file()),
        n_ctx=2048,
        n_threads=min(4, os.cpu_count() or 1),
        n_gpu_layers=0,
        verbose=False,
    )

    def generate_cpu(prompt):
        message = (
            "<|im_start|>user\n"
            + prompt
            + " /no_think<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        )
        response = llm(message, temperature=0, max_tokens=128, stop=["<|im_end|>"])
        return response["choices"][0]["text"], response["usage"]["completion_tokens"]

    return "llama.cpp CPU", generate_cpu


def run_trial(folder: Path, require_ollama=False):
    folder.mkdir(parents=True, exist_ok=False)
    registry = AgentRegistry(folder / "registry.json")
    agents = ensure_research_agents(folder / "catalog", folder / "work", registry)
    backend, generate = infer_engine(require_ollama)
    results = []

    def task(agent_id, objective, expected):
        record = next(agent for agent in agents if agent.agent_id == agent_id)
        started = time.monotonic()
        text, tokens = generate(
            f"You are the {record.name}. {objective} Return only JSON, no markdown or explanation."
        )
        fence = chr(96) * 3
        data = json.loads(
            text.strip().removeprefix(fence + "json").removesuffix(fence).strip()
        )
        if data != expected or not tokens:
            raise ValueError(f"{agent_id}: risultato inatteso {data}")
        runtime = Path(record.manifest_path).parent / "runtime.py"
        payload = json.dumps(data, sort_keys=True)
        completed = subprocess.run(
            [
                sys.executable,
                str(runtime),
                "--workspace",
                record.workspace,
                "--task",
                payload,
            ],
            capture_output=True,
            check=True,
            timeout=20,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = json.loads(completed.stdout)
        saved = Path(record.workspace) / "agent-report.md"
        if (
            output["status"] != "COMPLETED"
            or output["external_writes"]
            or output["surf_writes"]
            or not saved.read_text(encoding="utf-8").endswith(payload + "\n")
        ):
            raise ValueError("Report non verificato")
        results.append(
            {
                "agent": agent_id,
                "output": data,
                "tokens": tokens,
                "seconds": round(time.monotonic() - started, 2),
            }
        )
        return json.loads(saved.read_text(encoding="utf-8").splitlines()[-1])

    checked = task(
        "multi-source-agent",
        "Compare two catalogs. Catalog 1: A=40, B=30, C=19. Catalog 2: A=40, B=30, C=29. Keep only matching entries. Return a flat JSON object mapping matching letter to numeric price.",
        {"A": 40, "B": 30},
    )
    totals = {key: checked[key] + fee for key, fee in {"A": 2, "B": 15}.items()}
    task(
        "price-comparison-agent",
        f"Final costs including shipping in EUR: {json.dumps(totals)}. Select the smallest numeric cost. Return exactly keys winner (letter) and total (integer).",
        {"winner": "A", "total": 42},
    )
    report = {"status": "PASS", "model": MODEL, "engine": backend, "runs": results}
    (folder / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


if __name__ == "__main__":
    print(
        json.dumps(run_trial(Path(sys.argv[1]) / uuid4().hex, "--ollama" in sys.argv))
    )
