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

from .forms import VersionUploadForm
from .models import Project, ProjectVersion
from .services.storage import CreateProjectInput, create_project, update_version, upload_new_version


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

def build_3mf_bytes_variant(*, x0: float) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        model_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>
          <vertex x="{x0}" y="0" z="0" />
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
    return buf.getvalue()

def build_stl_bytes() -> bytes:
    # Minimal ASCII STL.
    return b"solid test\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid test\n"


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
                v = upload_new_version(project=p, uploaded_3mf=f, notes="first")
                self.assertTrue(v.fs_relpath.endswith(f"users/{self.u1.id}/projects/{p.slug}/v001"))

    def test_version_form_accepts_int_and_semver(self):
        f = SimpleUploadedFile("bin.3mf", build_3mf_bytes(), content_type="application/octet-stream")

        form1 = VersionUploadForm(data={"version": "12"}, files={"file_3mf": f})
        self.assertTrue(form1.is_valid(), form1.errors.as_json())
        self.assertEqual(form1.cleaned_data["version"], "12")

        form2 = VersionUploadForm(data={"version": "1.2.3"}, files={"file_3mf": f})
        self.assertTrue(form2.is_valid(), form2.errors.as_json())
        self.assertEqual(form2.cleaned_data["version"], "1.2.3")

        form3 = VersionUploadForm(data={"version": "v1.2.3-alpha.1"}, files={"file_3mf": f})
        self.assertTrue(form3.is_valid(), form3.errors.as_json())
        self.assertEqual(form3.cleaned_data["version"], "1.2.3-alpha.1")

    def test_version_upload_with_stl(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="With STL", slug="with-stl"))
                f3 = SimpleUploadedFile("a.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                fstl = SimpleUploadedFile("a.stl", build_stl_bytes(), content_type="application/sla")
                v = upload_new_version(project=p, uploaded_3mf=f3, uploaded_stl=fstl, notes="")
                self.assertTrue(v.stl_relpath.endswith(f"users/{self.u1.id}/projects/{p.slug}/v001/model.stl"))
                self.assertTrue(bool(v.stl_sha256))
                self.assertTrue(v.stl_size_bytes > 0)

    def test_update_version_notes_and_remove_stl(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Edit", slug="edit"))
                f3 = SimpleUploadedFile("a.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                fstl = SimpleUploadedFile("a.stl", build_stl_bytes(), content_type="application/sla")
                v = upload_new_version(project=p, uploaded_3mf=f3, uploaded_stl=fstl, notes="old")

                v2 = update_version(version=v, remove_stl=True, notes="new notes")
                self.assertEqual(v2.version_number, v.version_number)
                self.assertEqual(v2.notes, "new notes")
                self.assertFalse(bool(v2.stl_relpath))
                self.assertEqual(v2.stl_size_bytes, 0)

    def test_version_allocation(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="P", slug="p"))
                f1 = SimpleUploadedFile("a.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                f2 = SimpleUploadedFile("b.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                v1 = upload_new_version(project=p, uploaded_3mf=f1, notes="")
                v2 = upload_new_version(project=p, uploaded_3mf=f2, notes="")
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
                v = upload_new_version(project=p, uploaded_3mf=f, notes="")
                # Even without an embedded 3MF thumbnail, we should generate a preview image.
                self.assertTrue(bool(v.thumb_relpath))
                self.assertTrue((Path(td) / v.thumb_relpath).exists())
                c = Client()
                self.assertTrue(c.login(username="u1", password="pw"))
                url = f"/projects/{p.slug}/versions/{v.version_number}/mesh/"
                resp = c.get(url)
                self.assertEqual(resp.status_code, 200)
                payload = resp.json()
                self.assertTrue(payload.get("ok"))

                etag1 = resp.headers.get("ETag") or ""
                self.assertTrue(bool(etag1))
                resp2 = c.get(url, **{"HTTP_IF_NONE_MATCH": etag1})
                self.assertEqual(resp2.status_code, 304)

                # Overwrite the model on disk; endpoint should return a new ETag and 200.
                model_path = Path(td) / v.fs_relpath / "model.3mf"
                model_path.write_bytes(build_3mf_bytes_variant(x0=2.0))

                resp3 = c.get(url, **{"HTTP_IF_NONE_MATCH": etag1})
                self.assertEqual(resp3.status_code, 200)
                etag3 = resp3.headers.get("ETag") or ""
                self.assertNotEqual(etag1, etag3)
                payload3 = resp3.json()
                self.assertTrue(payload3.get("ok"))

    def test_scan_library_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            with override_settings(LIBRARY_ROOT=Path(td)):
                p = create_project(self.u1, CreateProjectInput(title="Scan", slug="scan"))
                f = SimpleUploadedFile("s.3mf", build_3mf_bytes(), content_type="application/octet-stream")
                fstl = SimpleUploadedFile("s.stl", build_stl_bytes(), content_type="application/sla")
                upload_new_version(project=p, uploaded_3mf=f, uploaded_stl=fstl, notes="hello")

                ProjectVersion.objects.all().delete()
                Project.objects.all().delete()

                call_command("scan_library")
                self.assertEqual(Project.objects.count(), 1)
                self.assertEqual(ProjectVersion.objects.count(), 1)
                pv = ProjectVersion.objects.first()
                self.assertTrue(bool(pv.stl_relpath))

    def test_size_bytes_filter(self):
        from .templatetags.sizefmt import size_bytes

        self.assertEqual(size_bytes(0), "0 bytes")
        self.assertEqual(size_bytes(1), "1 bytes")
        self.assertEqual(size_bytes(1023), "1023 bytes")
        self.assertEqual(size_bytes(1024), "1 kb")
        self.assertEqual(size_bytes(1536), "1.5 kb")
        self.assertEqual(size_bytes(1024 * 1024), "1 mb")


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
