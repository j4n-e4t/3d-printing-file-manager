from __future__ import annotations

from pathlib import Path

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, JsonResponse
from django.http import HttpResponseNotModified
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .forms import (
    ProjectCreateForm,
    ProjectEditForm,
    SetupSuperuserForm,
    UserSettingsForm,
    VersionEditForm,
    VersionUploadForm,
)
from .models import Project, ProjectVersion
from .middleware import is_setup_complete
from .services.storage import (
    CreateProjectInput,
    create_project,
    delete_project_to_trash,
    delete_version_to_trash,
    ensure_user_library,
    get_latest_version_for_project,
    get_library_root,
    update_version,
    update_project_manifest,
    upload_new_version,
)


User = get_user_model()

def _is_htmx(request: HttpRequest) -> bool:
    return (request.headers.get("HX-Request") or "").lower() == "true"


def _abs_from_rel(relpath: str) -> Path:
    root = get_library_root()
    p = (root / relpath).resolve()
    try:
        p.relative_to(root)
    except Exception:
        raise PermissionDenied("Invalid path.")
    return p


def _get_owned_project(request: HttpRequest, slug: str) -> Project:
    return get_object_or_404(Project, owner=request.user, slug=slug)


@require_http_methods(["GET", "POST"])
def setup(request: HttpRequest) -> HttpResponse:
    # If setup already done, go home.
    if is_setup_complete():
        return redirect("library:dashboard")

    if request.method == "POST":
        form = SetupSuperuserForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                # Re-check under transaction to avoid races.
                if User.objects.filter(is_superuser=True).exists():
                    return redirect("library:dashboard")
                u = User.objects.create_user(
                    username=form.cleaned_data["username"],
                    email=form.cleaned_data.get("email") or "",
                    password=form.cleaned_data["password1"],
                )
                u.is_staff = True
                u.is_superuser = True
                u.save(update_fields=["is_staff", "is_superuser"])

            login(request, u)
            messages.success(request, "Setup complete.")
            return redirect("library:dashboard")
    else:
        form = SetupSuperuserForm()

    return render(request, "library/setup.html", {"form": form})


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    ensure_user_library(request.user)
    projects = Project.objects.filter(owner=request.user)
    projects = projects.order_by("-updated_at", "slug")
    return render(request, "library/dashboard.html", {"projects": projects})


@login_required
def project_list(request: HttpRequest) -> HttpResponse:
    # Alias of the homepage listing.
    return redirect(reverse("library:dashboard"))


@login_required
@require_http_methods(["GET", "POST"])
def user_settings(request: HttpRequest) -> HttpResponse:
    ensure_user_library(request.user)
    if request.method == "POST":
        form = UserSettingsForm(request.POST)
        if form.is_valid():
            u = request.user
            u.email = form.cleaned_data.get("email") or ""
            u.first_name = form.cleaned_data.get("first_name") or ""
            u.last_name = form.cleaned_data.get("last_name") or ""
            u.save(update_fields=["email", "first_name", "last_name"])
            messages.success(request, "Settings saved.")
            return redirect("library:user_settings")
    else:
        u = request.user
        form = UserSettingsForm(initial={"email": u.email, "first_name": u.first_name, "last_name": u.last_name})
    return render(request, "library/settings.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
def project_new(request: HttpRequest) -> HttpResponse:
    ensure_user_library(request.user)
    if request.method == "POST":
        form = ProjectCreateForm(request.POST, request.FILES)
        if form.is_valid():
            inp = CreateProjectInput(
                title=form.cleaned_data["title"],
                description=form.cleaned_data.get("description") or "",
                tags=form.cleaned_data.get("tags") or "",
            )
            try:
                project = create_project(request.user, inp)
                # Optional initial upload.
                if form.cleaned_data.get("file_3mf"):
                    v = upload_new_version(
                        project=project,
                        uploaded_3mf=form.cleaned_data["file_3mf"],
                        uploaded_stl=form.cleaned_data.get("file_stl"),
                        notes="",
                    )
                    messages.success(request, f"Project created and uploaded v{v.version_number:03d}.")
                else:
                    messages.success(request, "Project created.")
                return redirect("library:project_detail", slug=project.slug)
            except Exception as e:
                messages.error(request, f"Failed to create project: {e}")
    else:
        form = ProjectCreateForm()
    return render(request, "library/project_new.html", {"form": form})


@login_required
def project_detail(request: HttpRequest, slug: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    versions_qs = ProjectVersion.objects.filter(project=project).order_by("-version_number")
    latest_version = versions_qs.first()
    versions = versions_qs[:50]
    version_count = versions_qs.count()
    upload_form = VersionUploadForm()
    return render(
        request,
        "library/project_detail.html",
        {
            "project": project,
            "latest_version": latest_version,
            "versions": versions,
            "version_count": version_count,
            "upload_form": upload_form,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def project_edit(request: HttpRequest, slug: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    if request.method == "POST":
        form = ProjectEditForm(request.POST)
        if form.is_valid():
            project.title = form.cleaned_data["title"].strip()
            project.description = (form.cleaned_data.get("description") or "").strip()
            project.tags = (form.cleaned_data.get("tags") or "").strip()
            project.save(update_fields=["title", "description", "tags", "updated_at"])
            update_project_manifest(project)
            messages.success(request, "Project updated.")
            return redirect("library:project_detail", slug=project.slug)
    else:
        form = ProjectEditForm(
            initial={
                "title": project.title,
                "description": project.description,
                "tags": project.tags,
            },
        )
    return render(request, "library/project_edit.html", {"project": project, "form": form})


@login_required
@require_http_methods(["POST"])
def project_delete(request: HttpRequest, slug: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    try:
        delete_project_to_trash(project)
        messages.success(request, "Project moved to trash.")
    except Exception as e:
        messages.error(request, f"Failed to delete project: {e}")
        return redirect("library:project_detail", slug=slug)
    return redirect("library:dashboard")


@login_required
@require_http_methods(["GET", "POST"])
def project_upload_modal(request: HttpRequest, slug: str) -> HttpResponse:
    """
    HTMX modal for uploading a new version.
    """
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)

    if request.method == "GET":
        if not _is_htmx(request):
            return redirect("library:project_detail", slug=project.slug)
        form = VersionUploadForm()
        return render(request, "library/partials/upload_modal.html", {"project": project, "form": form})

    form = VersionUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        # For HTMX, return 200 so the modal swaps in with inline errors.
        if _is_htmx(request):
            return render(request, "library/partials/upload_modal.html", {"project": project, "form": form})
        messages.error(request, "Fix the upload form errors.")
        return redirect("library:project_detail", slug=project.slug)

    try:
        requested = (form.cleaned_data.get("version") or "").strip()
        version_number = int(requested) if requested.isdigit() else None
        version_label = "" if requested.isdigit() else (requested or "")
        v = upload_new_version(
            project=project,
            uploaded_3mf=form.cleaned_data["file_3mf"],
            uploaded_stl=form.cleaned_data.get("file_stl"),
            notes=form.cleaned_data.get("notes") or "",
            version_number=version_number,
            version_label=version_label,
        )
        messages.success(request, f"Uploaded {v.display_version}.")
    except Exception as e:
        form.add_error(None, f"Upload failed: {e}")
        # Same: return 200 for HTMX to display the error in the modal.
        if _is_htmx(request):
            return render(request, "library/partials/upload_modal.html", {"project": project, "form": form})
        messages.error(request, f"Upload failed: {e}")
        return redirect("library:project_detail", slug=project.slug)

    url = reverse("library:project_detail", kwargs={"slug": project.slug})
    if _is_htmx(request):
        resp = HttpResponse("")
        resp["HX-Redirect"] = url
        return resp
    return redirect(url)


@login_required
@require_http_methods(["POST"])
def project_upload(request: HttpRequest, slug: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    form = VersionUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Fix the upload form errors.")
        return redirect("library:project_detail", slug=project.slug)
    try:
        requested = (form.cleaned_data.get("version") or "").strip()
        version_number = int(requested) if requested.isdigit() else None
        version_label = "" if requested.isdigit() else (requested or "")
        v = upload_new_version(
            project=project,
            uploaded_3mf=form.cleaned_data["file_3mf"],
            uploaded_stl=form.cleaned_data.get("file_stl"),
            notes=form.cleaned_data.get("notes") or "",
            version_number=version_number,
            version_label=version_label,
        )
        messages.success(request, f"Uploaded {v.display_version}.")
    except Exception as e:
        messages.error(request, f"Upload failed: {e}")
    return redirect("library:project_detail", slug=project.slug)


@login_required
def version_detail(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    versions_qs = ProjectVersion.objects.filter(project=project).order_by("-version_number")
    v = get_object_or_404(versions_qs, version_number=version_number)
    versions = versions_qs[:50]
    version_count = versions_qs.count()
    return render(
        request,
        "library/version_detail.html",
        {
            "project": project,
            "version": v,
            "versions": versions,
            "version_count": version_count,
        },
    )

@login_required
@require_http_methods(["POST"])
def version_delete(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    try:
        delete_version_to_trash(v)
        messages.success(request, f"Deleted {v.display_version}.")
    except Exception as e:
        messages.error(request, f"Failed to delete version: {e}")
        return redirect("library:version_detail", slug=project.slug, version_number=version_number)
    return redirect("library:project_detail", slug=project.slug)


@login_required
@require_http_methods(["GET", "POST"])
def version_edit(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)

    if request.method == "POST":
        form = VersionEditForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                update_version(
                    version=v,
                    uploaded_3mf=form.cleaned_data.get("file_3mf"),
                    uploaded_stl=form.cleaned_data.get("file_stl"),
                    remove_stl=bool(form.cleaned_data.get("remove_stl")),
                    notes=form.cleaned_data.get("notes") or "",
                )
                messages.success(request, f"Updated v{v.version_number:03d}.")
                return redirect("library:version_detail", slug=project.slug, version_number=v.version_number)
            except Exception as e:
                form.add_error(None, f"Update failed: {e}")
    else:
        form = VersionEditForm(initial={"notes": v.notes, "remove_stl": False})

    return render(request, "library/version_edit.html", {"project": project, "version": v, "form": form})


@login_required
def version_download(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    abs_dir = _abs_from_rel(v.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        raise Http404("File missing on disk.")
    return FileResponse(model_path.open("rb"), as_attachment=True, filename=v.original_filename or model_path.name)


@login_required
def version_download_stl(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    if not v.stl_relpath:
        raise Http404("No STL for this version.")
    stl_path = _abs_from_rel(v.stl_relpath)
    if not stl_path.exists():
        raise Http404("File missing on disk.")
    filename = v.stl_original_filename or stl_path.name
    return FileResponse(stl_path.open("rb"), as_attachment=True, filename=filename)


@login_required
def version_thumbnail(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    if not v.thumb_relpath:
        raise Http404("No thumbnail.")
    thumb_path = _abs_from_rel(v.thumb_relpath)
    if not thumb_path.exists():
        raise Http404("Thumbnail missing on disk.")

    st = thumb_path.stat()
    etag = f'W/"{int(st.st_mtime_ns)}-{int(st.st_ctime_ns)}-{int(st.st_size)}-{int(getattr(st, "st_ino", 0))}"'
    if (request.headers.get("If-None-Match") or "") == etag:
        resp = HttpResponseNotModified()
        resp["ETag"] = etag
        resp["Cache-Control"] = "no-store"
        return resp

    resp = FileResponse(thumb_path.open("rb"), content_type="image/png")
    resp["ETag"] = etag
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
def version_mesh(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    abs_dir = _abs_from_rel(v.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        raise Http404("File missing on disk.")

    st = model_path.stat()
    # Include more than mtime/size so "replace file but preserve timestamps" still invalidates.
    etag = f'W/"{int(st.st_mtime_ns)}-{int(st.st_ctime_ns)}-{int(st.st_size)}-{int(getattr(st, "st_ino", 0))}"'
    if (request.headers.get("If-None-Match") or "") == etag:
        resp = HttpResponseNotModified()
        resp["ETag"] = etag
        resp["Cache-Control"] = "no-store"
        return resp

    from .services.threemf import extract_first_mesh

    mesh, err = extract_first_mesh(model_path)
    if err:
        resp = JsonResponse({"ok": False, "error": err}, status=422)
        resp["ETag"] = etag
        resp["Cache-Control"] = "no-store"
        return resp
    resp = JsonResponse({"ok": True, "mesh": mesh})
    resp["ETag"] = etag
    resp["Cache-Control"] = "no-store"
    return resp
