"""What this machine has: memory, GPU and free disk, for choosing a local model."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

GB = 2**30
"""Bytes in a gigabyte as operating systems report memory (GiB)."""


@dataclass(frozen=True)
class Machine:
    os: str
    """darwin, win32 or linux."""
    arch: str
    """arm64 or x64."""
    ram_gb: float
    chip: str = ""
    apple_silicon: bool = False
    gpu_name: str | None = None
    """An NVIDIA GPU, if one was found."""
    vram_gb: float | None = None
    free_disk_gb: float = 0.0

    def describe(self) -> str:
        parts = [self.chip or f"{self.os} {self.arch}", f"{self.ram_gb:.0f} GB memory"]
        if self.apple_silicon:
            parts[1] += " (shared with the GPU)"
        if self.gpu_name:
            parts.append(f"{self.gpu_name} ({self.vram_gb:.0f} GB)")
        parts.append(f"{self.free_disk_gb:.0f} GB free disk")
        return ", ".join(parts)


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_meminfo(text: str) -> float:
    """Total memory in GB from Linux /proc/meminfo."""
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) * 1024 / GB
    return 0.0


def parse_nvidia_smi(text: str) -> tuple[str, float] | None:
    """The largest NVIDIA GPU from `nvidia-smi --query-gpu=name,memory.total
    --format=csv,noheader,nounits` (memory in MiB)."""
    best = None
    for line in text.strip().splitlines():
        name, _, mib = line.rpartition(",")
        try:
            gb = float(mib) * 1024 * 1024 / GB
        except ValueError:
            continue
        if best is None or gb > best[1]:
            best = (name.strip(), gb)
    return best


def _ram_gb() -> float:
    if sys.platform == "darwin":
        out = _run(["sysctl", "-n", "hw.memsize"]).strip()
        return int(out) / GB if out.isdigit() else 0.0
    if sys.platform == "win32":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
        return status.ullTotalPhys / GB
    try:
        return parse_meminfo(Path("/proc/meminfo").read_text())
    except OSError:
        return 0.0


def _arch() -> str:
    machine = platform.machine().lower()
    return "arm64" if machine in ("arm64", "aarch64") else "x64"


def detect(disk_path: Path) -> Machine:
    arch = _arch()
    chip = ""
    if sys.platform == "darwin":
        chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
    gpu = None
    if sys.platform != "darwin" and shutil.which("nvidia-smi"):
        gpu = parse_nvidia_smi(
            _run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total",
                    "--format=csv,noheader,nounits",
                ]
            )
        )
    probe = disk_path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free / GB if probe.exists() else 0.0
    return Machine(
        os=sys.platform,
        arch=arch,
        ram_gb=_ram_gb(),
        chip=chip or platform.processor() or "",
        apple_silicon=sys.platform == "darwin" and arch == "arm64",
        gpu_name=gpu[0] if gpu else None,
        vram_gb=gpu[1] if gpu else None,
        free_disk_gb=free,
    )


def platform_key(machine: Machine) -> str | None:
    """Which llama-server build suits this machine; None when there is none."""
    if machine.os == "darwin":
        return "macos-arm64" if machine.apple_silicon else None
    if machine.os == "win32":
        if machine.arch != "x64":
            return None
        return "windows-x64-cuda" if machine.gpu_name else "windows-x64-cpu"
    if machine.arch == "arm64":
        return "linux-arm64-cpu"
    return "linux-x64-cuda" if machine.gpu_name else "linux-x64-cpu"
