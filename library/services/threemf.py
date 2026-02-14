from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any, Optional, Tuple
from xml.etree import ElementTree as ET


def _find_thumbnail_member(z: zipfile.ZipFile) -> Optional[str]:
    names = z.namelist()
    lower_map = {n.lower(): n for n in names}
    candidates = [
        "thumbnail.png",
        "metadata/thumbnail.png",
        "metadata/thumbnail.jpg",
        "metadata/thumbnail.jpeg",
    ]
    for c in candidates:
        if c in lower_map:
            return lower_map[c]

    # Otherwise pick the first image under Metadata/
    for n in names:
        nl = n.lower()
        if nl.startswith("metadata/") and (nl.endswith(".png") or nl.endswith(".jpg") or nl.endswith(".jpeg")):
            return n
    return None


def try_extract_thumbnail(three_mf_path: Path, out_path: Path) -> Optional[Path]:
    try:
        with zipfile.ZipFile(three_mf_path, "r") as z:
            member = _find_thumbnail_member(z)
            if not member:
                return None
            data = z.read(member)
    except Exception:
        return None

    out_path.write_bytes(data)
    return out_path


def inspect_3mf_for_metadata(three_mf_path: Path) -> dict[str, Any]:
    extracted: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(three_mf_path, "r") as z:
            # 3MF spec uses 3D/3dmodel.model; be flexible on casing.
            model_member = None
            for n in z.namelist():
                if n.lower() == "3d/3dmodel.model":
                    model_member = n
                    break
            if model_member is None:
                extracted["has_model_xml"] = False
                return extracted

            xml_bytes = z.read(model_member)
            extracted["has_model_xml"] = True
    except Exception:
        extracted["has_model_xml"] = False
        return extracted

    try:
        root = ET.fromstring(xml_bytes)
        # model element has attributes like unit="millimeter"
        unit = root.attrib.get("unit")
        if unit:
            extracted["unit"] = unit

        # Count objects
        # Namespace-agnostic: match tags ending in 'object'
        obj_count = 0
        for el in root.iter():
            if el.tag.endswith("object"):
                obj_count += 1
        extracted["object_count"] = obj_count
    except Exception:
        # Keep best-effort
        pass

    return extracted


def _strip_ns(tag: str) -> str:
    # "{ns}local" -> "local"
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def extract_first_mesh(three_mf_path: Path, *, max_vertices: int = 250_000, max_triangles: int = 500_000) -> Tuple[dict[str, Any], Optional[str]]:
    """
    Extract a single mesh (vertices + triangles) from a 3MF.

    Returns (mesh_dict, error_message). If error_message is not None, mesh_dict may be partial.
    Mesh dict schema:
      {
        "unit": "millimeter" | ... | None,
        "vertices": [[x,y,z], ...],
        "triangles": [[i,j,k], ...],
      }
    """
    try:
        with zipfile.ZipFile(three_mf_path, "r") as z:
            model_member = None
            for n in z.namelist():
                if n.lower() == "3d/3dmodel.model":
                    model_member = n
                    break
            if model_member is None:
                return {"unit": None, "vertices": [], "triangles": []}, "3D/3dmodel.model not found"
            xml_bytes = z.read(model_member)
    except Exception as e:
        return {"unit": None, "vertices": [], "triangles": []}, f"Failed to open 3MF: {e}"

    try:
        root = ET.fromstring(xml_bytes)
    except Exception as e:
        return {"unit": None, "vertices": [], "triangles": []}, f"Failed to parse model XML: {e}"

    unit = root.attrib.get("unit")

    # Find first <mesh> element under any <object>.
    mesh_el = None
    for el in root.iter():
        if _strip_ns(el.tag) == "mesh":
            mesh_el = el
            break

    if mesh_el is None:
        return {"unit": unit, "vertices": [], "triangles": []}, "No <mesh> found"

    verts_el = None
    tris_el = None
    for child in mesh_el:
        t = _strip_ns(child.tag)
        if t == "vertices":
            verts_el = child
        elif t == "triangles":
            tris_el = child

    if verts_el is None or tris_el is None:
        return {"unit": unit, "vertices": [], "triangles": []}, "Mesh missing vertices/triangles"

    vertices: list[list[float]] = []
    for v in verts_el:
        if _strip_ns(v.tag) != "vertex":
            continue
        if len(vertices) >= max_vertices:
            return {"unit": unit, "vertices": [], "triangles": []}, f"Mesh too large (>{max_vertices} vertices)"
        try:
            x = float(v.attrib.get("x", "0"))
            y = float(v.attrib.get("y", "0"))
            z = float(v.attrib.get("z", "0"))
        except Exception:
            x, y, z = 0.0, 0.0, 0.0
        vertices.append([x, y, z])

    triangles: list[list[int]] = []
    for t in tris_el:
        if _strip_ns(t.tag) != "triangle":
            continue
        if len(triangles) >= max_triangles:
            return {"unit": unit, "vertices": [], "triangles": []}, f"Mesh too large (>{max_triangles} triangles)"
        try:
            v1 = int(t.attrib.get("v1", "0"))
            v2 = int(t.attrib.get("v2", "0"))
            v3 = int(t.attrib.get("v3", "0"))
        except Exception:
            v1, v2, v3 = 0, 0, 0
        triangles.append([v1, v2, v3])

    return {"unit": unit, "vertices": vertices, "triangles": triangles}, None
