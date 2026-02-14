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
from unittest.mock import patch

from .models import Project, ProjectVersion
from .services.storage import CreateProjectInput, create_project, ensure_user_library, upload_new_version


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


class LibraryMVPTests(TestCase):
    def setUp(self) -> None:
        self.u1 = User.objects.create_user(username="u1", password="pw")
        self.u2 = User.objects.create_user(username="u2", password="pw")

    def test_storage_path_generation_and_upload(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                ensure_user_library(self.u1)
                p = create_project(self.u1, CreateProjectInput(title="Test Project", slug="test-proj"))
                f = SimpleUploadedFile("thing.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                pv = upload_new_version(project=p, uploaded_file=f, notes="first")
                self.assertTrue(pv.fs_relpath.endswith("users/%s/projects/%s/v001" % (self.u1.id, p.slug)))

    def test_version_allocation_two_uploads(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="VTest", slug="vtest"))
                f1 = SimpleUploadedFile("a.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                f2 = SimpleUploadedFile("b.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                pv1 = upload_new_version(project=p, uploaded_file=f1, notes="")
                pv2 = upload_new_version(project=p, uploaded_file=f2, notes="")
                self.assertEqual(pv1.version_number, 1)
                self.assertEqual(pv2.version_number, 2)

    def test_permission_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Private", slug="private"))
                c = Client()
                self.assertTrue(c.login(username="u2", password="pw"))
                resp = c.get(f"/projects/{p.slug}/")
                self.assertEqual(resp.status_code, 404)

    def test_thumbnail_extraction(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Thumb", slug="thumb"))
                f = SimpleUploadedFile("t.3mf", build_3mf_bytes(include_thumbnail=True), content_type="application/octet-stream")
                pv = upload_new_version(project=p, uploaded_file=f, notes="")
                self.assertTrue(bool(pv.thumb_relpath))
                thumb_path = Path(td) / pv.thumb_relpath
                self.assertTrue(thumb_path.exists())

    def test_manifest_roundtrip_scan_rebuild(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Scan", slug="scan"))
                f = SimpleUploadedFile("s.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                upload_new_version(project=p, uploaded_file=f, notes="hello")

                # Blow away DB rows, then restore from FS.
                ProjectVersion.objects.all().delete()
                Project.objects.all().delete()
                call_command("scan_library")
                self.assertEqual(Project.objects.count(), 1)
                self.assertEqual(ProjectVersion.objects.count(), 1)

    def test_mesh_endpoint(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Mesh", slug="mesh"))
                f = SimpleUploadedFile("m.3mf", build_3mf_bytes(include_thumbnail=False), content_type="application/octet-stream")
                pv = upload_new_version(project=p, uploaded_file=f, notes="")

                c = Client()
                self.assertTrue(c.login(username="u1", password="pw"))
                resp = c.get(f"/projects/{p.slug}/versions/{pv.version_number}/mesh/")
                self.assertEqual(resp.status_code, 200)
                payload = resp.json()
                self.assertTrue(payload.get("ok"))
                mesh = payload.get("mesh") or {}
                self.assertTrue(len(mesh.get("vertices") or []) > 0)
                self.assertTrue(len(mesh.get("triangles") or []) > 0)

    def test_admin_link_visible_for_superuser(self):
        su = User.objects.create_superuser(username="admin", password="pw", email="a@a.com")
        c = Client()
        self.assertTrue(c.login(username="admin", password="pw"))
        resp = c.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'href="/admin/"', resp.content)

    def test_open_in_slicer_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(
                LIBRARY_ROOT=Path(td),
                ENABLE_SLICER_LAUNCH=True,
                SLICER_COMMANDS={"prusa": {"label": "PrusaSlicer", "argv": ["echo", "{file}"]}},
            ):
                p = create_project(self.u1, CreateProjectInput(title="Slice", slug="slice"))
                f = SimpleUploadedFile("m.3mf", build_3mf_bytes(include_thumbnail=False), content_type="application/octet-stream")
                pv = upload_new_version(project=p, uploaded_file=f, notes="")

                c = Client()
                self.assertTrue(c.login(username="u1", password="pw"))

                with patch("library.services.slicers.subprocess.Popen") as popen:
                    r1 = c.post(f"/projects/{p.slug}/open/prusa/")
                    self.assertEqual(r1.status_code, 302)
                    r2 = c.post(f"/projects/{p.slug}/versions/{pv.version_number}/open/prusa/")
                    self.assertEqual(r2.status_code, 302)
                    self.assertTrue(popen.called)
