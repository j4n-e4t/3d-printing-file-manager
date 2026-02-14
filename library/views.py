from __future__ import annotations

from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .forms import ProjectCreateForm, ProjectEditForm, UserSettingsForm, VersionUploadForm
from .models import Project, ProjectVersion
from .services.slicers import get_slicers, launch_slicer
from .services.storage import (
    CreateProjectInput,
    delete_project_to_trash,
    ensure_user_library,
    get_library_root,
    project_dir,
    update_project_manifest,
    upload_new_version,
)


def _abs_from_rel(relpath: str) -> Path:
    root = get_library_root()
    p = (root / relpath).resolve()
    # Ensure path stays within root.
    try:
        p.relative_to(root)
    except Exception:
        raise PermissionDenied("Invalid path.")
    return p


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    ensure_user_library(request.user)
    q = (request.GET.get("q") or "").strip()
    projects = Project.objects.filter(owner=request.user)
    if q:
        projects = projects.filter(
            Q(title__icontains=q)
            | Q(tags__icontains=q)
            | Q(versions__notes__icontains=q)
            | Q(versions__original_filename__icontains=q)
        ).distinct()
    recent = projects.order_by("-updated_at")[:12]
    return render(request, "library/dashboard.html", {"q": q, "recent_projects": recent})


@login_required
def project_list(request: HttpRequest) -> HttpResponse:
    ensure_user_library(request.user)
    q = (request.GET.get("q") or "").strip()
    projects = Project.objects.filter(owner=request.user)
    if q:
        projects = projects.filter(
            Q(title__icontains=q)
            | Q(tags__icontains=q)
            | Q(versions__notes__icontains=q)
            | Q(versions__original_filename__icontains=q)
        ).distinct()
    return render(request, "library/project_list.html", {"projects": projects, "q": q})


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
        form = ProjectCreateForm(request.POST)
        if form.is_valid():
            inp = CreateProjectInput(
                title=form.cleaned_data["title"],
                slug=form.cleaned_data.get("slug") or None,
                description=form.cleaned_data.get("description") or "",
                tags=form.cleaned_data.get("tags") or "",
            )
            project = None
            try:
                from .services.storage import create_project

                project = create_project(request.user, inp)
            except Exception as e:
                messages.error(request, f"Failed to create project: {e}")
            if project:
                messages.success(request, "Project created.")
                return redirect("library:project_detail", slug=project.slug)
    else:
        form = ProjectCreateForm()
    return render(request, "library/project_new.html", {"form": form})


def _get_owned_project(request: HttpRequest, slug: str) -> Project:
    return get_object_or_404(Project, owner=request.user, slug=slug)


@login_required
def project_detail(request: HttpRequest, slug: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    versions = ProjectVersion.objects.filter(project=project).order_by("-version_number")
    upload_form = VersionUploadForm()
    slicers = get_slicers()
    return render(
        request,
        "library/project_detail.html",
        {"project": project, "versions": versions, "upload_form": upload_form, "slicers": slicers},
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
            initial={"title": project.title, "description": project.description, "tags": project.tags}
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
    return redirect("library:project_list")


@login_required
@require_http_methods(["POST"])
def project_upload(request: HttpRequest, slug: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    form = VersionUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        versions = ProjectVersion.objects.filter(project=project).order_by("-version_number")
        return render(
            request,
            "library/project_detail.html",
            {"project": project, "versions": versions, "upload_form": form},
            status=400,
        )

    try:
        pv = upload_new_version(project=project, uploaded_file=form.cleaned_data["file"], notes=form.cleaned_data.get("notes") or "")
        messages.success(request, f"Uploaded v{pv.version_number:03d}.")
    except Exception as e:
        messages.error(request, f"Upload failed: {e}")
    return redirect("library:project_detail", slug=project.slug)


@login_required
def version_detail(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    pv = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    slicers = get_slicers()
    return render(request, "library/version_detail.html", {"project": project, "version": pv, "slicers": slicers})


@login_required
def version_download(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    pv = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    abs_dir = _abs_from_rel(pv.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        raise Http404("File missing on disk.")
    return FileResponse(model_path.open("rb"), as_attachment=True, filename=pv.original_filename or model_path.name)


@login_required
def version_thumbnail(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    pv = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    if not pv.thumb_relpath:
        raise Http404("No thumbnail.")
    thumb_path = _abs_from_rel(pv.thumb_relpath)
    if not thumb_path.exists():
        raise Http404("Thumbnail missing on disk.")
    return FileResponse(thumb_path.open("rb"), content_type="image/png")


@login_required
@require_http_methods(["POST"])
def project_open_latest_in_slicer(request: HttpRequest, slug: str, slicer_id: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    pv = (
        ProjectVersion.objects.filter(project=project)
        .order_by("-version_number")
        .first()
    )
    if pv is None:
        messages.error(request, "No versions to open.")
        return redirect("library:project_detail", slug=project.slug)

    abs_dir = _abs_from_rel(pv.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        messages.error(request, "Latest version file is missing on disk.")
        return redirect("library:project_detail", slug=project.slug)

    try:
        launch_slicer(slicer_id=slicer_id, file_path=model_path)
        messages.success(request, f"Opening latest version in slicer.")
    except Exception as e:
        messages.error(request, f"Failed to open slicer: {e}")
    return redirect("library:project_detail", slug=project.slug)


@login_required
@require_http_methods(["POST"])
def version_open_in_slicer(request: HttpRequest, slug: str, version_number: int, slicer_id: str) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    pv = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    abs_dir = _abs_from_rel(pv.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        messages.error(request, "File missing on disk.")
        return redirect("library:version_detail", slug=project.slug, version_number=pv.version_number)

    try:
        launch_slicer(slicer_id=slicer_id, file_path=model_path)
        messages.success(request, f"Opening in slicer.")
    except Exception as e:
        messages.error(request, f"Failed to open slicer: {e}")
    return redirect("library:version_detail", slug=project.slug, version_number=pv.version_number)


@login_required
def version_mesh(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    pv = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    abs_dir = _abs_from_rel(pv.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        raise Http404("File missing on disk.")

    from .services.threemf import extract_first_mesh

    mesh, err = extract_first_mesh(model_path)
    if err:
        return JsonResponse({"ok": False, "error": err}, status=422)
    return JsonResponse({"ok": True, "mesh": mesh})
