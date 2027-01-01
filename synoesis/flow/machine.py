"""What this machine is: memory, cores, graphics card, disk. Read, never assumed."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import psutil


def _run(command: list[str], timeout: float = 15) -> str:
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
            errors="replace", creationflags=0x08000000 if os.name == "nt" else 0,
        )  # fmt: skip
        return done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def docker_memory_mb() -> int | None:
    """Memory Docker may use: that of WSL on Windows, of the machine elsewhere."""
    found = _run(["docker", "version", "--format", "{{.Server.Version}}"])
    total = _run(["docker", "info", "--format", "{{.MemTotal}}"], 60) if found else ""
    return int(total) // 2**20 if total.isdigit() else None


def container_limit_mb() -> int | None:
    """Limit of the container this program runs in, if any."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            value = Path(path).read_text(encoding="ascii").strip()
        except OSError:
            continue
        if value.isdigit() and int(value) < 2**50:
            return int(value) // 2**20
    return None


def graphics_card() -> dict[str, Any] | None:
    """A CUDA card, and whether the installed libraries can use it."""
    line = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if not line:
        return None
    name, _, memory = line.splitlines()[0].rpartition(",")
    return {
        "name": name.strip(),
        "memory_mb": int(memory) if memory.strip().isdigit() else None,
        "usable": cuda_ready(),
    }


@lru_cache(maxsize=1)
def cuda_ready() -> bool:
    try:
        import onnxruntime

        return "CUDAExecutionProvider" in onnxruntime.get_available_providers()
    except ImportError:
        return False


def detect(docker: bool = True) -> dict[str, Any]:
    memory, disk = psutil.virtual_memory(), shutil.disk_usage(Path.cwd())
    limit = container_limit_mb()
    return {
        "system": f"{platform.system()} {platform.release()}",
        "memory_mb": min(memory.total // 2**20, limit or 10**9),
        "available_mb": memory.available // 2**20,
        "docker_memory_mb": docker_memory_mb() if docker else None,
        "cores": psutil.cpu_count(logical=False) or os.cpu_count() or 1,
        "threads": os.cpu_count() or 1,
        "gpu": graphics_card(),
        "disk_free_gb": round(disk.free / 1e9, 1),
    }


def suggest(machine: dict[str, Any], analysed_per_hour: float | None = None) -> str:
    """Profile for this machine. The total counts, and what the calibration measured: a machine
    with memory but a slow processor is still a small one."""
    memory, gpu = machine["memory_mb"], machine.get("gpu") or {}
    if memory < 12_000 or machine["cores"] <= 2:
        return "léger"
    if analysed_per_hour is not None and analysed_per_hour < 300:
        return "léger"
    if gpu.get("usable") or memory >= 28_000:
        return "puissant"
    return "standard"
