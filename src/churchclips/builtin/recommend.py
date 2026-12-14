"""Which built-in model suits this machine, leaving room for the app."""

from __future__ import annotations

from dataclasses import dataclass

from churchclips.builtin.catalog import Catalog, CatalogModel
from churchclips.builtin.hardware import Machine

RESERVED_GB = 8.0
"""Kept free for the operating system, Whisper (about 3.5 GB) and the app."""
TIGHT = 0.9


@dataclass(frozen=True)
class Fit:
    model: CatalogModel
    status: str
    """fits, tight, slow (CPU only), too big, or no disk."""
    reason: str

    @property
    def usable(self) -> bool:
        return self.status in ("fits", "tight", "slow")


def fast_memory_gb(m: Machine) -> float | None:
    """Memory the model can use at full speed (GPU), or None without a usable GPU."""
    if m.apple_silicon:
        share = m.ram_gb * (2 / 3 if m.ram_gb <= 36 else 3 / 4)
        return max(0.0, min(share, m.ram_gb - RESERVED_GB))
    if m.vram_gb:
        return max(0.0, m.vram_gb - 1.0)
    return None


def cpu_memory_gb(m: Machine) -> float:
    return max(0.0, m.ram_gb - RESERVED_GB)


def assess(model: CatalogModel, m: Machine, installed: bool = False) -> Fit:
    need = model.memory_gb
    if not installed and m.free_disk_gb < model.size_gb + 1:
        return Fit(model, "no disk", f"needs {model.size_gb:.0f} GB of disk")
    fast = fast_memory_gb(m)
    if fast is not None and need <= fast * TIGHT:
        return Fit(model, "fits", f"needs about {need:.0f} GB of {fast:.0f} GB")
    if fast is not None and need <= fast:
        return Fit(model, "tight", f"needs about {need:.0f} GB of {fast:.0f} GB: little to spare")
    if not m.apple_silicon and need <= cpu_memory_gb(m):
        where = "doesn't fit on the GPU; " if fast is not None else ""
        return Fit(model, "slow", f"{where}runs on the CPU from system memory: much slower")
    available = fast if fast is not None else cpu_memory_gb(m)
    return Fit(model, "too big", f"needs about {need:.0f} GB; {available:.0f} GB available")


def recommend(
    catalog: Catalog, m: Machine, installed: set[str] | None = None
) -> tuple[list[Fit], Fit | None, str]:
    """Every model's fit, the recommended one (or None), and a sentence explaining it."""
    installed = installed or set()
    fits = [assess(model, m, model.id in installed) for model in catalog.models]
    # The best model that runs at full speed, even with little to spare (the reserve for
    # the system, Whisper and the app is already kept free); else the best slow one.
    choice = next((f for f in fits if f.status in ("fits", "tight")), None)
    if choice is None:
        choice = next((f for f in fits if f.status == "slow"), None)
    if choice is None:
        return (
            fits,
            None,
            (
                "None of the built-in models fits this machine with room for the app. "
                "Use Claude, or LM Studio on a larger computer on the network."
            ),
        )
    why = f"{choice.model.name} is the best model that fits ({choice.reason})."
    if choice.status == "tight":
        why += " Close other large apps while it runs."
    if choice.status == "slow":
        why += " It will run on the CPU, so expect a long wait per sermon."
    if choice.model.last_resort:
        why += " It is small: expect weaker clips than the larger models."
    return fits, choice, why
