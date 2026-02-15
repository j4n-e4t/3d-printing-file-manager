from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils.text import slugify

from ..models import Project, ProjectVersion, UserLibrary
from .threemf import inspect_3mf_for_metadata, try_extract_thumbnail
from .preview import render_preview_png_from_3mf

logger = logging.getLogger(__name__)

_ONE_BY_ONE_PNG = base64.b64decode(
    b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+XGZsAAAAASUVORK5CYII="
)

User = get_user_model()


def get_library_root() -> Path:
    return Path(getattr(settings, "LIBRARY_ROOT")).resolve()


def safe_mkdir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def ensure_user_library(user: User) -> UserLibrary:
    root_relpath = f"users/{user.id}"
    ul, _ = UserLibrary.objects.get_or_create(user=user, defaults={"root_relpath": root_relpath})
    if ul.root_relpath != root_relpath:
        ul.root_relpath = root_relpath
        ul.save(update_fields=["root_relpath"])

    safe_mkdir(get_library_root() / ul.root_relpath / "projects")
    safe_mkdir(get_library_root() / "trash")
    return ul


def project_base_relpath(user: User, project_slug: str) -> str:
    return f"users/{user.id}/projects/{project_slug}"


def project_dir(user: User, project_slug: str) -> Path:
    return get_library_root() / project_base_relpath(user, project_slug)


def project_manifest_path(user: User, project_slug: str) -> Path:
    return project_dir(user, project_slug) / "project.json"


def version_folder_name(version_number: int) -> str:
    return f"v{version_number:03d}"


def version_dir(user: User, project_slug: str, version_number: int) -> Path:
    return project_dir(user, project_slug) / version_folder_name(version_number)


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def move_to_trash(abs_path: Path, trash_reason: str) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    trash_root = get_library_root() / "trash" / ts
    safe_mkdir(trash_root)
    dest = trash_root / f"{abs_path.name}.{trash_reason}"
    if dest.exists():
        dest = trash_root / f"{abs_path.name}.{trash_reason}.{os.getpid()}"
    shutil.move(str(abs_path), str(dest))
    return dest


@dataclass(frozen=True)
class CreateProjectInput:
    title: str
    slug: Optional[str] = None
    description: str = ""
    tags: str = ""


def create_project(user: User, inp: CreateProjectInput) -> Project:
    ensure_user_library(user)
    slug = slugify(inp.slug or inp.title)[:128]
    if not slug:
        slug = f"project-{user.id}-{int(datetime.now(timezone.utc).timestamp())}"

    with transaction.atomic():
        project = Project.objects.create(
            owner=user,
            slug=slug,
            title=inp.title.strip(),
            description=inp.description.strip(),
            tags=inp.tags.strip(),
        )

    try:
        safe_mkdir(project_dir(user, project.slug))
        update_project_manifest(project)
        return project
    except Exception:
        project.delete()
        raise


def update_project_manifest(project: Project) -> None:
    user = project.owner
    safe_mkdir(project_dir(user, project.slug))
    write_json(
        project_manifest_path(user, project.slug),
        {
            "schema_version": 4,
            "owner_user_id": user.id,
            "slug": project.slug,
            "title": project.title,
            "description": project.description,
            "tags": project.tags,
            "created_at": project.created_at.isoformat(),
            "updated_at": project.updated_at.isoformat(),
        },
    )


def delete_project_to_trash(project: Project) -> Path:
    pdir = project_dir(project.owner, project.slug)
    if pdir.exists():
        dest = move_to_trash(pdir, "project")
    else:
        dest = get_library_root() / "trash"
    project.delete()
    return dest


def get_latest_version_for_project(project: Project) -> Optional[ProjectVersion]:
    return ProjectVersion.objects.filter(project=project).order_by("-version_number").first()

def delete_version_to_trash(version: ProjectVersion) -> Path:
    """Delete a single version (DB row + version directory), moving the version folder into trash."""
    project = version.project
    vdir = version_dir(project.owner, project.slug, version.version_number)

    # Prefer moving files first; if this fails we keep the DB row intact.
    moved_to: Path | None = None
    if vdir.exists():
        moved_to = move_to_trash(vdir, "version")
        dest = moved_to
    else:
        dest = get_library_root() / "trash"

    try:
        with transaction.atomic():
            Project.objects.select_for_update().filter(pk=project.pk).get()
            deleted, _ = ProjectVersion.objects.filter(pk=version.pk).delete()
            if deleted == 0:
                raise ValueError("Version no longer exists.")
            project.save(update_fields=["updated_at"])
    except Exception:
        # Best-effort rollback of the filesystem move to avoid leaving a DB row pointing at missing files.
        if moved_to is not None and moved_to.exists() and not vdir.exists():
            try:
                safe_mkdir(vdir.parent)
                shutil.move(str(moved_to), str(vdir))
            except Exception:
                pass
        raise

    update_project_manifest(project)
    return dest


def _alloc_next_version_number(project: Project) -> int:
    latest = ProjectVersion.objects.filter(project=project).aggregate(Max("version_number")).get("version_number__max")
    return int(latest or 0) + 1


def _create_version_row_with_retry(project: Project, version_number: int, **kwargs) -> ProjectVersion:
    for _ in range(5):
        try:
            return ProjectVersion.objects.create(project=project, version_number=version_number, **kwargs)
        except IntegrityError:
            version_number += 1
    return ProjectVersion.objects.create(project=project, version_number=version_number, **kwargs)

def _write_uploaded_file(uploaded_file, *, tmp_path: Path, final_path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with tmp_path.open("wb") as out:
        for chunk in uploaded_file.chunks():
            out.write(chunk)
            h.update(chunk)
            size += len(chunk)
    sha256 = h.hexdigest()
    tmp_path.replace(final_path)
    return sha256, size


def upload_new_version(
    *,
    project: Project,
    uploaded_3mf,  # Django UploadedFile
    uploaded_stl=None,  # Django UploadedFile
    notes: str = "",
    version_number: int | None = None,
    version_label: str = "",
) -> ProjectVersion:
    with transaction.atomic():
        Project.objects.select_for_update().filter(pk=project.pk).get()
        vlabel = (version_label or "").strip()
        if vlabel:
            exists_label = ProjectVersion.objects.filter(project=project, version_label=vlabel).exists()
            if exists_label:
                raise ValueError(f"Version {vlabel} already exists.")
        if version_number is None:
            next_n = _alloc_next_version_number(project)
            v = _create_version_row_with_retry(
                project,
                next_n,
                version_label=vlabel,
                original_filename=getattr(uploaded_3mf, "name", "model.3mf"),
                sha256="",
                size_bytes=0,
                stl_original_filename=getattr(uploaded_stl, "name", "") if uploaded_stl else "",
                stl_sha256="",
                stl_size_bytes=0,
                notes=notes or "",
                fs_relpath="",
                thumb_relpath="",
                stl_relpath="",
                extracted_json={},
            )
        else:
            if int(version_number) < 1:
                raise ValueError("Version number must be >= 1.")
            exists = ProjectVersion.objects.filter(project=project, version_number=int(version_number)).exists()
            if exists:
                raise ValueError(f"Version v{int(version_number):03d} already exists.")
            try:
                v = ProjectVersion.objects.create(
                    project=project,
                    version_number=int(version_number),
                    version_label=vlabel,
                    original_filename=getattr(uploaded_3mf, "name", "model.3mf"),
                    sha256="",
                    size_bytes=0,
                    stl_original_filename=getattr(uploaded_stl, "name", "") if uploaded_stl else "",
                    stl_sha256="",
                    stl_size_bytes=0,
                    notes=notes or "",
                    fs_relpath="",
                    thumb_relpath="",
                    stl_relpath="",
                    extracted_json={},
                )
            except IntegrityError:
                raise ValueError(f"Version v{int(version_number):03d} already exists.")

    vdir = version_dir(project.owner, project.slug, v.version_number)
    safe_mkdir(vdir)
    tmp_3mf = vdir / ".upload.3mf.tmp"
    final_3mf = vdir / "model.3mf"
    tmp_stl = vdir / ".upload.stl.tmp"
    final_stl = vdir / "model.stl"

    try:
        sha256_3mf, size_3mf = _write_uploaded_file(uploaded_3mf, tmp_path=tmp_3mf, final_path=final_3mf)

        sha256_stl = ""
        size_stl = 0
        if uploaded_stl is not None:
            sha256_stl, size_stl = _write_uploaded_file(uploaded_stl, tmp_path=tmp_stl, final_path=final_stl)

        extracted: dict[str, Any] = inspect_3mf_for_metadata(final_3mf)
        thumb_out = vdir / "thumbnail.png"

        # Prefer a deterministic server-side preview image; fall back to embedded thumbnail.
        thumb_path = None
        ok, perr = render_preview_png_from_3mf(final_3mf, thumb_out)
        if ok:
            thumb_path = thumb_out
            extracted["thumbnail_source"] = "render"
        else:
            if perr:
                logger.warning("Preview render failed for %s: %s", final_3mf, perr)
            thumb_path = try_extract_thumbnail(final_3mf, thumb_out)
            extracted["thumbnail_source"] = "embedded" if thumb_path is not None else ""

        # Always ensure *some* thumbnail exists (tests/UI expect this), even if it's a placeholder.
        if thumb_path is None:
            try:
                thumb_out.write_bytes(_ONE_BY_ONE_PNG)
                thumb_path = thumb_out
                extracted["thumbnail_source"] = "placeholder"
            except Exception:
                pass

        extracted["has_thumbnail"] = bool(thumb_path is not None)

        write_json(
            vdir / "version.json",
            {
                "schema_version": 4,
                "project_slug": project.slug,
                "version_number": v.version_number,
                "version_label": v.version_label or None,
                "original_filename": v.original_filename,
                "sha256": sha256_3mf,
                "size_bytes": size_3mf,
                "notes": v.notes,
                "created_at": v.created_at.isoformat(),
                "model_filename": "model.3mf",
                "stl_original_filename": v.stl_original_filename or None,
                "stl_sha256": sha256_stl or None,
                "stl_size_bytes": size_stl or None,
                "stl_filename": "model.stl" if uploaded_stl is not None else None,
                "thumbnail_filename": "thumbnail.png" if thumb_path is not None else None,
                "extracted": extracted,
            },
        )
        if notes:
            (vdir / "notes.md").write_text(notes + "\n", encoding="utf-8")

        v.sha256 = sha256_3mf
        v.size_bytes = size_3mf
        v.fs_relpath = str(Path(project_base_relpath(project.owner, project.slug)) / version_folder_name(v.version_number))
        v.thumb_relpath = str(Path(v.fs_relpath) / "thumbnail.png") if thumb_path is not None else ""
        v.stl_sha256 = sha256_stl
        v.stl_size_bytes = size_stl
        v.stl_relpath = str(Path(v.fs_relpath) / "model.stl") if uploaded_stl is not None else ""
        v.extracted_json = extracted
        v.save(
            update_fields=[
                "sha256",
                "size_bytes",
                "fs_relpath",
                "thumb_relpath",
                "stl_sha256",
                "stl_size_bytes",
                "stl_relpath",
                "extracted_json",
            ]
        )
    except Exception:
        try:
            v.delete()
        finally:
            try:
                if vdir.exists():
                    shutil.rmtree(vdir)
            except Exception:
                pass
        raise

    project.save(update_fields=["updated_at"])
    update_project_manifest(project)
    return v


def update_version(
    *,
    version: ProjectVersion,
    uploaded_3mf=None,  # Django UploadedFile
    uploaded_stl=None,  # Django UploadedFile
    remove_stl: bool = False,
    notes: str | None = None,
) -> ProjectVersion:
    """Update an existing version in-place.

    Supported changes:
    - replace the .3mf file (recomputes sha/size, re-inspects metadata, re-extracts thumbnail)
    - replace or remove the optional STL file
    - edit notes
    """

    project = version.project

    with transaction.atomic():
        Project.objects.select_for_update().filter(pk=project.pk).get()
        v = ProjectVersion.objects.select_for_update().get(pk=version.pk)

        vdir = version_dir(project.owner, project.slug, v.version_number)
        safe_mkdir(vdir)

        # Start from current state.
        sha256_3mf = v.sha256
        size_3mf = int(v.size_bytes or 0)
        extracted: dict[str, Any] = dict(v.extracted_json or {})
        thumb_path: Optional[Path] = (vdir / "thumbnail.png") if v.thumb_relpath else None

        # Replace 3MF.
        if uploaded_3mf is not None:
            tmp_3mf = vdir / ".edit.3mf.tmp"
            final_3mf = vdir / "model.3mf"
            sha256_3mf, size_3mf = _write_uploaded_file(uploaded_3mf, tmp_path=tmp_3mf, final_path=final_3mf)
            v.original_filename = getattr(uploaded_3mf, "name", "model.3mf")

            extracted = inspect_3mf_for_metadata(final_3mf)
            thumb_out = vdir / "thumbnail.png"

            thumb_path = None
            ok, perr = render_preview_png_from_3mf(final_3mf, thumb_out)
            if ok:
                thumb_path = thumb_out
                extracted["thumbnail_source"] = "render"
            else:
                if perr:
                    logger.warning("Preview render failed for %s: %s", final_3mf, perr)
                thumb_path = try_extract_thumbnail(final_3mf, thumb_out)
                extracted["thumbnail_source"] = "embedded" if thumb_path is not None else ""

            if thumb_path is None:
                try:
                    thumb_out.write_bytes(_ONE_BY_ONE_PNG)
                    thumb_path = thumb_out
                    extracted["thumbnail_source"] = "placeholder"
                except Exception:
                    pass

            extracted["has_thumbnail"] = bool(thumb_path is not None)
            if thumb_path is None and (vdir / "thumbnail.png").exists():
                try:
                    (vdir / "thumbnail.png").unlink()
                except Exception:
                    pass

        # Replace/remove STL.
        sha256_stl = v.stl_sha256
        size_stl = int(v.stl_size_bytes or 0)
        stl_present = bool(v.stl_relpath)
        final_stl = vdir / "model.stl"

        if uploaded_stl is not None:
            tmp_stl = vdir / ".edit.stl.tmp"
            sha256_stl, size_stl = _write_uploaded_file(uploaded_stl, tmp_path=tmp_stl, final_path=final_stl)
            v.stl_original_filename = getattr(uploaded_stl, "name", "") or ""
            stl_present = True
        elif remove_stl:
            if final_stl.exists():
                try:
                    final_stl.unlink()
                except Exception:
                    pass
            v.stl_original_filename = ""
            sha256_stl = ""
            size_stl = 0
            stl_present = False

        # Notes.
        if notes is not None:
            v.notes = (notes or "").strip()
            notes_path = vdir / "notes.md"
            if v.notes:
                notes_path.write_text(v.notes + "\n", encoding="utf-8")
            else:
                if notes_path.exists():
                    try:
                        notes_path.unlink()
                    except Exception:
                        pass

        # Persist DB + version.json.
        v.sha256 = sha256_3mf
        v.size_bytes = size_3mf
        v.extracted_json = extracted
        v.thumb_relpath = str(Path(v.fs_relpath) / "thumbnail.png") if thumb_path is not None else ""
        v.stl_sha256 = sha256_stl
        v.stl_size_bytes = size_stl
        v.stl_relpath = str(Path(v.fs_relpath) / "model.stl") if stl_present else ""
        v.save(
            update_fields=[
                "original_filename",
                "sha256",
                "size_bytes",
                "stl_original_filename",
                "stl_sha256",
                "stl_size_bytes",
                "stl_relpath",
                "thumb_relpath",
                "notes",
                "extracted_json",
            ]
        )

        vjson = {
            "schema_version": 4,
            "project_slug": project.slug,
            "version_number": v.version_number,
            "version_label": v.version_label or None,
            "original_filename": v.original_filename,
            "sha256": v.sha256,
            "size_bytes": v.size_bytes,
            "notes": v.notes,
            "created_at": v.created_at.isoformat(),
            "model_filename": "model.3mf",
            "stl_original_filename": v.stl_original_filename or None,
            "stl_sha256": v.stl_sha256 or None,
            "stl_size_bytes": v.stl_size_bytes or None,
            "stl_filename": "model.stl" if stl_present else None,
            "thumbnail_filename": "thumbnail.png" if v.thumb_relpath else None,
            "extracted": extracted,
        }
        write_json(vdir / "version.json", vjson)

        project.save(update_fields=["updated_at"])
        update_project_manifest(project)
        return v
