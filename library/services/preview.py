from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Optional, Tuple

from .threemf import extract_first_mesh

logger = logging.getLogger(__name__)


def _clamp01(x: float) -> float:
    if x < 0.0:
        return 0.0
    if x > 1.0:
        return 1.0
    return x


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _normalize(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def _rot_x(v: tuple[float, float, float], a: float) -> tuple[float, float, float]:
    ca = math.cos(a)
    sa = math.sin(a)
    return (v[0], v[1] * ca - v[2] * sa, v[1] * sa + v[2] * ca)


def _rot_y(v: tuple[float, float, float], a: float) -> tuple[float, float, float]:
    ca = math.cos(a)
    sa = math.sin(a)
    return (v[0] * ca + v[2] * sa, v[1], -v[0] * sa + v[2] * ca)


def render_preview_png_from_3mf(
    three_mf_path: Path,
    out_path: Path,
    *,
    size: int = 640,
    max_triangles: int = 35_000,
) -> tuple[bool, Optional[str]]:
    """
    Best-effort server-side render of a 3MF into a PNG thumbnail.

    This is intentionally simple (no z-buffer); it should be fast, deterministic,
    and dependency-light (Pillow only).
    """
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except Exception as e:
        return False, f"Pillow not installed: {e}"

    mesh, err = extract_first_mesh(three_mf_path)
    if err:
        return False, err

    vertices = mesh.get("vertices") or []
    triangles = mesh.get("triangles") or []
    if not vertices or not triangles:
        return False, "No mesh data"

    # Bounding box.
    minx = miny = minz = float("inf")
    maxx = maxy = maxz = float("-inf")
    for x, y, z in vertices:
        if x < minx:
            minx = x
        if y < miny:
            miny = y
        if z < minz:
            minz = z
        if x > maxx:
            maxx = x
        if y > maxy:
            maxy = y
        if z > maxz:
            maxz = z

    cx = (minx + maxx) / 2.0
    cy = (miny + maxy) / 2.0
    cz = (minz + maxz) / 2.0
    sx = maxx - minx
    sy = maxy - miny
    sz = maxz - minz
    maxdim = max(sx, sy, sz) or 1.0
    scale = 2.0 / maxdim  # normalize into ~[-1,1]

    # Fixed isometric-ish view.
    ang_y = math.radians(35.0)
    ang_x = math.radians(25.0)

    # Transform all vertices once.
    v_cam: list[tuple[float, float, float]] = []
    for x, y, z in vertices:
        vx = (x - cx) * scale
        vy = (y - cy) * scale
        vz = (z - cz) * scale
        vr = _rot_x(_rot_y((vx, vy, vz), ang_y), ang_x)
        # Camera at origin looking along +Z; push model forward.
        v_cam.append((vr[0], vr[1], vr[2] + 3.2))

    # Downsample triangles deterministically for large meshes.
    if len(triangles) > max_triangles:
        step = max(1, len(triangles) // max_triangles)
        triangles = triangles[::step]

    w = h = int(size)
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Simple lighting.
    light = _normalize((0.3, 0.9, 1.0))
    base = (0x0B, 0x5F, 0xFF)
    edge = (0x14, 0x14, 0x14)

    # Painter's algorithm: far-to-near by average Z.
    tri_items: list[tuple[float, tuple[int, int, int]]] = []
    for t in triangles:
        try:
            i0, i1, i2 = int(t[0]), int(t[1]), int(t[2])
        except Exception:
            continue
        if i0 < 0 or i1 < 0 or i2 < 0:
            continue
        if i0 >= len(v_cam) or i1 >= len(v_cam) or i2 >= len(v_cam):
            continue
        zavg = (v_cam[i0][2] + v_cam[i1][2] + v_cam[i2][2]) / 3.0
        tri_items.append((zavg, (i0, i1, i2)))
    tri_items.sort(key=lambda x: x[0], reverse=True)

    # Projection scale (tuned so normalized models fill the frame).
    proj = 0.52 * w

    def project(v: tuple[float, float, float]) -> tuple[float, float]:
        x, y, z = v
        z = z or 1e-6
        px = (x / z) * proj + w / 2.0
        py = (-(y / z)) * proj + h / 2.0
        return (px, py)

    for _, (i0, i1, i2) in tri_items:
        p0 = v_cam[i0]
        p1 = v_cam[i1]
        p2 = v_cam[i2]

        # Normal in camera space.
        e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
        n = _normalize(_cross(e1, e2))
        intensity = 0.18 + 0.82 * abs(_dot(n, light))
        intensity = _clamp01(intensity)

        fill = (int(base[0] * intensity), int(base[1] * intensity), int(base[2] * intensity))

        q0 = project(p0)
        q1 = project(p1)
        q2 = project(p2)

        draw.polygon([q0, q1, q2], fill=fill)

    # A subtle outline pass helps definition for low-poly renders.
    for _, (i0, i1, i2) in tri_items[:: max(1, len(tri_items) // 8000)]:
        q0 = project(v_cam[i0])
        q1 = project(v_cam[i1])
        q2 = project(v_cam[i2])
        draw.line([q0, q1, q2, q0], fill=edge, width=1)

    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, format="PNG", optimize=True)
    except Exception as e:
        return False, f"Failed to write thumbnail: {e}"

    return True, None

