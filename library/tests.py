from __future__ import annotations

import base64
import io
import tempfile
import zipfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings

from .models import Project, ProjectGroup, ProjectVersion
from .services.storage import CreateGroupInput, CreateProjectInput, create_group, create_project, upload_new_version


User = get_user_model()


_ONE_BY_ONE_PNG = base64.b64decode(
    b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+XGZsAAAAASUVORK5CYII="
)


def build_3mf_bytes(*, include_thumbnail: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        model_xml = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>
          <vertex x="0" y="0" z="0" />
          <vertex x="1" y="0" z="0" />
          <vertex x="0" y="1" z="0" />
        </vertices>
        <triangles>
          <triangle v1="0" v2="1" v3="2" />
        </triangles>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1"></item>
  </build>
</model>
"""
        z.writestr("3D/3dmodel.model", model_xml)
        if include_thumbnail:
            z.writestr("Metadata/thumbnail.png", _ONE_BY_ONE_PNG)
    return buf.getvalue()


class LibraryTests(TestCase):
    def setUp(self) -> None:
        # Setup is considered complete once *any* superuser exists.
        User.objects.create_superuser(username="root", password="pw", email="r@r.com")
        self.u1 = User.objects.create_user(username="u1", password="pw")
        self.u2 = User.objects.create_user(username="u2", password="pw")

    def test_project_version_upload_paths(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Gridfinity", slug="gridfinity"))
                f = SimpleUploadedFile("bin.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                v = upload_new_version(project=p, uploaded_file=f, notes="first")
                self.assertTrue(v.fs_relpath.endswith(f"users/{self.u1.id}/projects/{p.slug}/v001"))

    def test_version_allocation(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="P", slug="p"))
                f1 = SimpleUploadedFile("a.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                f2 = SimpleUploadedFile("b.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                v1 = upload_new_version(project=p, uploaded_file=f1, notes="")
                v2 = upload_new_version(project=p, uploaded_file=f2, notes="")
                self.assertEqual(v1.version_number, 1)
                self.assertEqual(v2.version_number, 2)

    def test_permission_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Private", slug="private"))
                c = Client()
                self.assertTrue(c.login(username="u2", password="pw"))
                resp = c.get(f"/projects/{p.slug}/")
                self.assertEqual(resp.status_code, 404)

    def test_mesh_endpoint(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Mesh", slug="mesh"))
                f = SimpleUploadedFile("m.3mf", build_3mf_bytes(include_thumbnail=False), content_type="application/octet-stream")
                v = upload_new_version(project=p, uploaded_file=f, notes="")
                c = Client()
                self.assertTrue(c.login(username="u1", password="pw"))
                resp = c.get(f"/projects/{p.slug}/versions/{v.version_number}/mesh/")
                self.assertEqual(resp.status_code, 200)
                payload = resp.json()
                self.assertTrue(payload.get("ok"))

    def test_groups_create_and_assign(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                g = create_group(self.u1, CreateGroupInput(title="Gridfinity", slug="gridfinity"))
                p = create_project(self.u1, CreateProjectInput(title="Bin", slug="bin", group_id=g.id))
                self.assertEqual(p.group_id, g.id)

    def test_scan_library_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                g = create_group(self.u1, CreateGroupInput(title="G", slug="g"))
                p = create_project(self.u1, CreateProjectInput(title="Scan", slug="scan", group_id=g.id))
                f = SimpleUploadedFile("s.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                upload_new_version(project=p, uploaded_file=f, notes="hello")

                ProjectVersion.objects.all().delete()
                Project.objects.all().delete()
                ProjectGroup.objects.all().delete()

                call_command("scan_library")
                self.assertEqual(Project.objects.count(), 1)
                self.assertEqual(ProjectVersion.objects.count(), 1)


class OnboardingTests(TestCase):
    def test_onboarding_redirects_until_superuser_exists(self):
        c = Client()
        r = c.get("/projects/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].endswith("/setup/"))

    def test_onboarding_creates_superuser(self):
        c = Client()
        r = c.get("/setup/")
        self.assertEqual(r.status_code, 200)
        r2 = c.post(
            "/setup/",
            data={
                "username": "admin",
                "email": "a@a.com",
                "password1": "Sufficiently-Long-Password-123!",
                "password2": "Sufficiently-Long-Password-123!",
            },
            follow=False,
        )
        self.assertEqual(r2.status_code, 302)
        self.assertTrue(r2["Location"].endswith("/"))
