"""Прогреть модель и узнать, сколько памяти она заняла. Общее для экспериментов и приложения."""

import os
import shlex
import subprocess

import ollama


def ask_gpu(gpu_ssh: str | None) -> str | None:
    """Видеокарта, на которой работает Ollama. None, если узнать её нельзя."""
    query = ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader"]
    if gpu_ssh:
        query = ["ssh", "-o", "BatchMode=yes", *shlex.split(gpu_ssh), " ".join(query)]
    elif os.environ.get("OLLAMA_HOST"):
        # Ollama может быть на другом компьютере, тогда местная nvidia-smi покажет не ту карту.
        return None
    try:
        return subprocess.run(query, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def warm_up(model: str, num_ctx: int, gpu_ssh: str | None) -> dict:
    """Загрузить модель до замеров и записать, сколько памяти она заняла."""
    ollama.chat(
        model=model,
        messages=[{"role": "user", "content": "Say ok"}],
        options={"num_ctx": num_ctx, "num_predict": 5},
        keep_alive="30m",
    )
    loaded = next(m for m in ollama.ps().models if m.model == model)
    return {
        "model": model,
        "num_ctx": num_ctx,
        "model_bytes": loaded.size,
        "model_vram_bytes": loaded.size_vram,
        "gpu": ask_gpu(gpu_ssh),
    }
