from __future__ import annotations

import argparse
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from library.models import Project, ProjectVersion
from library.services.storage import ensure_user_library, get_library_root, read_json


User = get_user_model()


class Command(BaseCommand):
    help = "Scan LIBRARY_ROOT and upsert Projects/Versions into the database from manifests."

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--user", type=int, default=None, help="Only scan a single user_id.")
        parser.add_argument("--rebuild", action="store_true", help="Delete DB rows before scanning (danger).")
        parser.add_argument(
            "--verify-hashes",
            action="store_true",
            help="Compute sha256 of model.3mf and warn if it mismatches version.json.",
        )

    def handle(self, *args, **options):
        root = get_library_root()
        user_id = options["user"]
        rebuild = options["rebuild"]
        verify = options["verify_hashes"]

        if rebuild:
            with transaction.atomic():
                if user_id is not None:
                    ProjectVersion.objects.filter(project__owner_id=user_id).delete()
                    Project.objects.filter(owner_id=user_id).delete()
                    self.stdout.write(self.style.WARNING(f"Deleted DB rows for user_id={user_id}"))
                else:
                    ProjectVersion.objects.all().delete()
                    Project.objects.all().delete()
                    self.stdout.write(self.style.WARNING("Deleted all Project/ProjectVersion rows"))

        user_dirs = [root / "users" / str(user_id)] if user_id is not None else list((root / "users").glob("*"))
        scanned_projects = 0
        scanned_versions = 0

        for udir in user_dirs:
            if not udir.is_dir():
                continue
            try:
                uid = int(udir.name)
            except ValueError:
                continue

            try:
                user = User.objects.get(pk=uid)
            except User.DoesNotExist:
                self.stdout.write(self.style.WARNING(f"Skipping unknown user_id={uid} (no auth user row)"))
                continue

            ensure_user_library(user)
            projects_dir = udir / "projects"
            if not projects_dir.exists():
                continue

            for pdir in projects_dir.glob("*"):
                if not pdir.is_dir():
                    continue
                pmanifest = pdir / "project.json"
                if not pmanifest.exists():
                    continue
                try:
                    pjson = read_json(pmanifest)
                except Exception as e:
                    self.stdout.write(self.style.WARNING(f"Bad project.json at {pmanifest}: {e}"))
                    continue

                slug = pjson.get("slug") or pdir.name
                title = pjson.get("title") or slug
                description = pjson.get("description") or ""
                tags = pjson.get("tags") or ""

                project, created = Project.objects.get_or_create(
                    owner=user,
                    slug=slug,
                    defaults={"title": title, "description": description, "tags": tags},
                )
                if not created:
                    dirty = False
                    for field, val in [("title", title), ("description", description), ("tags", tags)]:
                        if getattr(project, field) != val:
                            setattr(project, field, val)
                            dirty = True
                    if dirty:
                        project.save(update_fields=["title", "description", "tags", "updated_at"])

                scanned_projects += 1

                for vdir in pdir.glob("v[0-9][0-9][0-9]"):
                    if not vdir.is_dir():
                        continue
                    vmanifest = vdir / "version.json"
                    model_path = vdir / "model.3mf"
                    if not vmanifest.exists():
                        continue
                    try:
                        vjson = read_json(vmanifest)
                    except Exception as e:
                        self.stdout.write(self.style.WARNING(f"Bad version.json at {vmanifest}: {e}"))
                        continue

                    vn = int(vjson.get("version_number") or int(vdir.name.lstrip("v")))
                    sha256 = (vjson.get("sha256") or "").strip()
                    size_bytes = int(vjson.get("size_bytes") or (model_path.stat().st_size if model_path.exists() else 0))
                    original_filename = vjson.get("original_filename") or "model.3mf"
                    version_label = (vjson.get("version_label") or "").strip()
                    stl_original_filename = (vjson.get("stl_original_filename") or "").strip()
                    stl_sha256 = (vjson.get("stl_sha256") or "").strip()
                    stl_size_bytes = int(vjson.get("stl_size_bytes") or 0)
                    notes = vjson.get("notes") or ""
                    extracted = vjson.get("extracted") or {}

                    fs_relpath = str(Path("users") / str(uid) / "projects" / slug / vdir.name)
                    thumb_filename = vjson.get("thumbnail_filename") or ""
                    thumb_relpath = str(Path(fs_relpath) / thumb_filename) if thumb_filename else ""
                    stl_filename = (vjson.get("stl_filename") or "").strip()
                    stl_relpath = str(Path(fs_relpath) / stl_filename) if stl_filename else ""

                    pv, pv_created = ProjectVersion.objects.get_or_create(
                        project=project,
                        version_number=vn,
                        defaults={
                            "version_label": version_label,
                            "original_filename": original_filename,
                            "sha256": sha256,
                            "size_bytes": size_bytes,
                            "stl_original_filename": stl_original_filename,
                            "stl_sha256": stl_sha256,
                            "stl_size_bytes": stl_size_bytes,
                            "notes": notes,
                            "fs_relpath": fs_relpath,
                            "thumb_relpath": thumb_relpath,
                            "stl_relpath": stl_relpath,
                            "extracted_json": extracted,
                        },
                    )
                    if not pv_created:
                        dirty = False
                        for field, val in [
                            ("version_label", version_label),
                            ("original_filename", original_filename),
                            ("sha256", sha256),
                            ("size_bytes", size_bytes),
                            ("stl_original_filename", stl_original_filename),
                            ("stl_sha256", stl_sha256),
                            ("stl_size_bytes", stl_size_bytes),
                            ("notes", notes),
                            ("fs_relpath", fs_relpath),
                            ("thumb_relpath", thumb_relpath),
                            ("stl_relpath", stl_relpath),
                        ]:
                            if getattr(pv, field) != val:
                                setattr(pv, field, val)
                                dirty = True
                        if pv.extracted_json != extracted:
                            pv.extracted_json = extracted
                            dirty = True
                        if dirty:
                            pv.save(
                                update_fields=[
                                    "version_label",
                                    "original_filename",
                                    "sha256",
                                    "size_bytes",
                                    "stl_original_filename",
                                    "stl_sha256",
                                    "stl_size_bytes",
                                    "notes",
                                    "fs_relpath",
                                    "thumb_relpath",
                                    "stl_relpath",
                                    "extracted_json",
                                ]
                            )

                    scanned_versions += 1

                    if verify and model_path.exists() and sha256:
                        from library.services.storage import compute_sha256

                        actual = compute_sha256(model_path)
                        if actual != sha256:
                            self.stdout.write(self.style.WARNING(f"Hash mismatch for {model_path}: manifest={sha256} actual={actual}"))

        self.stdout.write(self.style.SUCCESS(f"Scan complete: projects={scanned_projects} versions={scanned_versions}"))
