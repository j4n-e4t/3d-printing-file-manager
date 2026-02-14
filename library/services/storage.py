from __future__ import annotations

import hashlib
import json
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


User = get_user_model()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_library_root() -> Path:
    # Always resolve to avoid macOS /var vs /private/var mismatches and to harden path checks.
    return Path(getattr(settings, "LIBRARY_ROOT")).resolve()


def safe_mkdir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def ensure_user_library(user: User) -> UserLibrary:
    # root_relpath is derived and stable.
    root_relpath = f"users/{user.id}"
    ul, _ = UserLibrary.objects.get_or_create(user=user, defaults={"root_relpath": root_relpath})
    if ul.root_relpath != root_relpath:
        ul.root_relpath = root_relpath
        ul.save(update_fields=["root_relpath"])

    root = get_library_root() / ul.root_relpath / "projects"
    safe_mkdir(root)
    safe_mkdir(get_library_root() / "trash")
    return ul


def project_base_relpath(user: User, slug: str) -> str:
    return f"users/{user.id}/projects/{slug}"


def project_dir(user: User, slug: str) -> Path:
    return get_library_root() / project_base_relpath(user, slug)


def project_manifest_path(user: User, slug: str) -> Path:
    return project_dir(user, slug) / "project.json"


def version_folder_name(version_number: int) -> str:
    return f"v{version_number:03d}"


def version_dir(user: User, slug: str, version_number: int) -> Path:
    return project_dir(user, slug) / version_folder_name(version_number)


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
    # Ensure unique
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
        pdir = project_dir(user, project.slug)
        safe_mkdir(pdir)
        manifest = {
            "schema_version": 1,
            "owner_user_id": user.id,
            "slug": project.slug,
            "title": project.title,
            "description": project.description,
            "tags": project.tags,
            "created_at": project.created_at.isoformat(),
            "updated_at": project.updated_at.isoformat(),
        }
        write_json(project_manifest_path(user, project.slug), manifest)
        return project
    except Exception:
        # Best-effort cleanup: if we failed to create the FS manifest, the DB row is not usable.
        project.delete()
        raise


def update_project_manifest(project: Project) -> None:
    user = project.owner
    manifest_path = project_manifest_path(user, project.slug)
    safe_mkdir(manifest_path.parent)
    manifest = {
        "schema_version": 1,
        "owner_user_id": user.id,
        "slug": project.slug,
        "title": project.title,
        "description": project.description,
        "tags": project.tags,
        "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
    }
    write_json(manifest_path, manifest)


def _alloc_next_version_number(project: Project) -> int:
    latest = ProjectVersion.objects.filter(project=project).aggregate(Max("version_number")).get("version_number__max")
    return int(latest or 0) + 1


def _create_version_row_with_retry(project: Project, version_number: int, **kwargs) -> ProjectVersion:
    # In rare races, unique constraint could conflict. Retry with bumped version_number.
    for _ in range(5):
        try:
            return ProjectVersion.objects.create(project=project, version_number=version_number, **kwargs)
        except IntegrityError:
            version_number += 1
    # Final attempt lets error bubble.
    return ProjectVersion.objects.create(project=project, version_number=version_number, **kwargs)


def upload_new_version(
    *,
    project: Project,
    uploaded_file,  # Django UploadedFile
    notes: str = "",
) -> ProjectVersion:
    ensure_user_library(project.owner)

    with transaction.atomic():
        Project.objects.select_for_update().filter(pk=project.pk).get()
        next_n = _alloc_next_version_number(project)
        # Create DB row after FS write? We create it first with placeholder values.
        pv = _create_version_row_with_retry(
            project,
            next_n,
            original_filename=getattr(uploaded_file, "name", "model.3mf"),
            sha256="",
            size_bytes=0,
            notes=notes or "",
            fs_relpath="",
            thumb_relpath="",
            extracted_json={},
        )

    # FS write happens outside the transaction to keep DB locks short.
    vdir = version_dir(project.owner, project.slug, pv.version_number)
    safe_mkdir(vdir)
    tmp_path = vdir / ".upload.tmp"
    final_path = vdir / "model.3mf"

    try:
        h = hashlib.sha256()
        size = 0
        with tmp_path.open("wb") as out:
            for chunk in uploaded_file.chunks():
                out.write(chunk)
                h.update(chunk)
                size += len(chunk)
        sha256 = h.hexdigest()
        tmp_path.replace(final_path)

        extracted: dict[str, Any] = inspect_3mf_for_metadata(final_path)
        thumb_path = try_extract_thumbnail(final_path, vdir / "thumbnail.png")
        if thumb_path is not None:
            extracted["has_thumbnail"] = True
            extracted["thumbnail_filename"] = "thumbnail.png"
        else:
            extracted["has_thumbnail"] = False

        version_manifest = {
            "schema_version": 1,
            "project_slug": project.slug,
            "owner_user_id": project.owner_id,
            "version_number": pv.version_number,
            "original_filename": pv.original_filename,
            "sha256": sha256,
            "size_bytes": size,
            "notes": pv.notes,
            "created_at": pv.created_at.isoformat(),
            "model_filename": "model.3mf",
            "thumbnail_filename": "thumbnail.png" if thumb_path is not None else None,
            "extracted": extracted,
        }
        write_json(vdir / "version.json", version_manifest)
        if notes:
            (vdir / "notes.md").write_text(notes + "\n", encoding="utf-8")

        pv.sha256 = sha256
        pv.size_bytes = size
        pv.fs_relpath = str(
            Path(project_base_relpath(project.owner, project.slug)) / version_folder_name(pv.version_number)
        )
        pv.thumb_relpath = str(Path(pv.fs_relpath) / "thumbnail.png") if thumb_path is not None else ""
        pv.extracted_json = extracted
        pv.save(update_fields=["sha256", "size_bytes", "fs_relpath", "thumb_relpath", "extracted_json"])
    except Exception:
        # Best-effort cleanup: remove DB row and any partial files.
        try:
            pv.delete()
        finally:
            try:
                if vdir.exists():
                    shutil.rmtree(vdir)
            except Exception:
                pass
        raise

    project.save(update_fields=["updated_at"])
    update_project_manifest(project)
    return pv


def delete_project_to_trash(project: Project) -> Path:
    pdir = project_dir(project.owner, project.slug)
    if pdir.exists():
        dest = move_to_trash(pdir, "project")
    else:
        dest = get_library_root() / "trash"
    project.delete()
    return dest
