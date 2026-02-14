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

from ..models import Project, ProjectGroup, ProjectVersion, UserLibrary
from .threemf import inspect_3mf_for_metadata, try_extract_thumbnail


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


def project_readme_path(user: User, project_slug: str) -> Path:
    return project_dir(user, project_slug) / "README.md"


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
class CreateGroupInput:
    title: str
    slug: Optional[str] = None
    description: str = ""


def create_group(user: User, inp: CreateGroupInput) -> ProjectGroup:
    slug = slugify(inp.slug or inp.title)[:128]
    if not slug:
        slug = f"group-{user.id}-{int(datetime.now(timezone.utc).timestamp())}"
    return ProjectGroup.objects.create(owner=user, slug=slug, title=inp.title.strip(), description=inp.description.strip())


@dataclass(frozen=True)
class CreateProjectInput:
    title: str
    slug: Optional[str] = None
    description: str = ""
    tags: str = ""
    group_id: Optional[int] = None


def create_project(user: User, inp: CreateProjectInput) -> Project:
    ensure_user_library(user)
    slug = slugify(inp.slug or inp.title)[:128]
    if not slug:
        slug = f"project-{user.id}-{int(datetime.now(timezone.utc).timestamp())}"

    group = None
    if inp.group_id:
        group = ProjectGroup.objects.filter(owner=user, id=inp.group_id).first()

    with transaction.atomic():
        project = Project.objects.create(
            owner=user,
            group=group,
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
            "schema_version": 3,
            "owner_user_id": user.id,
            "group_slug": project.group.slug if project.group_id else None,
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


def upload_new_version(
    *,
    project: Project,
    uploaded_file,  # Django UploadedFile
    notes: str = "",
) -> ProjectVersion:
    with transaction.atomic():
        Project.objects.select_for_update().filter(pk=project.pk).get()
        next_n = _alloc_next_version_number(project)
        v = _create_version_row_with_retry(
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

    vdir = version_dir(project.owner, project.slug, v.version_number)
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
        extracted["has_thumbnail"] = bool(thumb_path is not None)

        write_json(
            vdir / "version.json",
            {
                "schema_version": 2,
                "project_slug": project.slug,
                "version_number": v.version_number,
                "original_filename": v.original_filename,
                "sha256": sha256,
                "size_bytes": size,
                "notes": v.notes,
                "created_at": v.created_at.isoformat(),
                "model_filename": "model.3mf",
                "thumbnail_filename": "thumbnail.png" if thumb_path is not None else None,
                "extracted": extracted,
            },
        )
        if notes:
            (vdir / "notes.md").write_text(notes + "\n", encoding="utf-8")

        v.sha256 = sha256
        v.size_bytes = size
        v.fs_relpath = str(Path(project_base_relpath(project.owner, project.slug)) / version_folder_name(v.version_number))
        v.thumb_relpath = str(Path(v.fs_relpath) / "thumbnail.png") if thumb_path is not None else ""
        v.extracted_json = extracted
        v.save(update_fields=["sha256", "size_bytes", "fs_relpath", "thumb_relpath", "extracted_json"])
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

