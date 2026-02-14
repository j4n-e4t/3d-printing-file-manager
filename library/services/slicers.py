from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings


@dataclass(frozen=True)
class Slicer:
    slicer_id: str
    label: str
    argv: list[str]


def get_slicers() -> list[Slicer]:
    cfg: dict[str, Any] = getattr(settings, "SLICER_COMMANDS", {}) or {}
    out: list[Slicer] = []
    for slicer_id, entry in cfg.items():
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or slicer_id)
        argv = entry.get("argv") or []
        if not isinstance(argv, list) or not argv:
            continue
        out.append(Slicer(slicer_id=str(slicer_id), label=label, argv=[str(x) for x in argv]))
    return out


def launch_slicer(*, slicer_id: str, file_path: Path) -> None:
    if not getattr(settings, "ENABLE_SLICER_LAUNCH", True):
        raise RuntimeError("Slicer launching is disabled (ENABLE_SLICER_LAUNCH=0).")

    slicers = {s.slicer_id: s for s in get_slicers()}
    slicer = slicers.get(slicer_id)
    if slicer is None:
        raise RuntimeError(f"Unknown slicer: {slicer_id}")

    f = str(file_path)
    argv = [a.replace("{file}", f) for a in slicer.argv]
    # Fire-and-forget.
    subprocess.Popen(argv)

