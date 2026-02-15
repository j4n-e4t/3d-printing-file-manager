from __future__ import annotations

from pathlib import Path

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .forms import (
    GroupCreateForm,
    ProjectCreateForm,
    ProjectEditForm,
    SetupSuperuserForm,
    UserSettingsForm,
    VersionUploadForm,
)
from .models import Project, ProjectGroup, ProjectVersion
from .middleware import is_setup_complete
from .services.storage import (
    CreateGroupInput,
    CreateProjectInput,
    create_group,
    create_project,
    delete_project_to_trash,
    ensure_user_library,
    get_latest_version_for_project,
    get_library_root,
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
    q = (request.GET.get("q") or "").strip()
    group = (request.GET.get("group") or "").strip()
    projects = Project.objects.filter(owner=request.user).select_related("group")
    if group:
        projects = projects.filter(group__slug=group)
    if q:
        projects = projects.filter(
            Q(title__icontains=q)
            | Q(tags__icontains=q)
            | Q(versions__notes__icontains=q)
            | Q(versions__original_filename__icontains=q)
        ).distinct()
    projects = projects.order_by("-updated_at", "slug")
    groups = ProjectGroup.objects.filter(owner=request.user).order_by("title", "slug")
    return render(request, "library/dashboard.html", {"q": q, "projects": projects, "groups": groups, "group": group})


@login_required
def project_list(request: HttpRequest) -> HttpResponse:
    # Alias of the homepage listing.
    qs = request.META.get("QUERY_STRING") or ""
    url = reverse("library:dashboard")
    if qs:
        url = f"{url}?{qs}"
    return redirect(url)


@login_required
@require_http_methods(["GET", "POST"])
def groups(request: HttpRequest) -> HttpResponse:
    ensure_user_library(request.user)
    if request.method == "POST":
        form = GroupCreateForm(request.POST)
        if form.is_valid():
            inp = CreateGroupInput(
                title=form.cleaned_data["title"],
                slug=form.cleaned_data.get("slug") or None,
                description=form.cleaned_data.get("description") or "",
            )
            try:
                create_group(request.user, inp)
                messages.success(request, "Group created.")
                return redirect("library:groups")
            except Exception as e:
                messages.error(request, f"Failed to create group: {e}")
    else:
        form = GroupCreateForm()
    groups = ProjectGroup.objects.filter(owner=request.user).order_by("title", "slug")
    return render(request, "library/groups.html", {"form": form, "groups": groups})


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
    groups = list(ProjectGroup.objects.filter(owner=request.user).order_by("title", "slug"))
    if request.method == "POST":
        form = ProjectCreateForm(request.POST, request.FILES, groups=groups)
        if form.is_valid():
            inp = CreateProjectInput(
                title=form.cleaned_data["title"],
                description=form.cleaned_data.get("description") or "",
                tags=form.cleaned_data.get("tags") or "",
                group_id=form.cleaned_data.get("group_id") or None,
            )
            try:
                project = create_project(request.user, inp)
                # Optional initial upload.
                if form.cleaned_data.get("file"):
                    v = upload_new_version(project=project, uploaded_file=form.cleaned_data["file"], notes="")
                    messages.success(request, f"Project created and uploaded v{v.version_number:03d}.")
                else:
                    messages.success(request, "Project created.")
                return redirect("library:project_detail", slug=project.slug)
            except Exception as e:
                messages.error(request, f"Failed to create project: {e}")
    else:
        form = ProjectCreateForm(groups=groups)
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
    groups = list(ProjectGroup.objects.filter(owner=request.user).order_by("title", "slug"))
    if request.method == "POST":
        form = ProjectEditForm(request.POST, groups=groups)
        if form.is_valid():
            project.title = form.cleaned_data["title"].strip()
            project.description = (form.cleaned_data.get("description") or "").strip()
            project.tags = (form.cleaned_data.get("tags") or "").strip()
            gid = form.cleaned_data.get("group_id") or None
            project.group = ProjectGroup.objects.filter(owner=request.user, id=gid).first() if gid else None
            project.save(update_fields=["title", "description", "tags", "group", "updated_at"])
            update_project_manifest(project)
            messages.success(request, "Project updated.")
            return redirect("library:project_detail", slug=project.slug)
    else:
        form = ProjectEditForm(
            initial={
                "title": project.title,
                "description": project.description,
                "tags": project.tags,
                "group_id": project.group_id or "",
            },
            groups=groups,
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
        if _is_htmx(request):
            return render(request, "library/partials/upload_modal.html", {"project": project, "form": form}, status=422)
        messages.error(request, "Fix the upload form errors.")
        return redirect("library:project_detail", slug=project.slug)

    try:
        v = upload_new_version(project=project, uploaded_file=form.cleaned_data["file"], notes=form.cleaned_data.get("notes") or "")
        messages.success(request, f"Uploaded v{v.version_number:03d}.")
    except Exception as e:
        form.add_error(None, f"Upload failed: {e}")
        if _is_htmx(request):
            return render(request, "library/partials/upload_modal.html", {"project": project, "form": form}, status=422)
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
        v = upload_new_version(project=project, uploaded_file=form.cleaned_data["file"], notes=form.cleaned_data.get("notes") or "")
        messages.success(request, f"Uploaded v{v.version_number:03d}.")
    except Exception as e:
        messages.error(request, f"Upload failed: {e}")
    return redirect("library:project_detail", slug=project.slug)


@login_required
def version_detail(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    return render(request, "library/version_detail.html", {"project": project, "version": v})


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
def version_thumbnail(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    if not v.thumb_relpath:
        raise Http404("No thumbnail.")
    thumb_path = _abs_from_rel(v.thumb_relpath)
    if not thumb_path.exists():
        raise Http404("Thumbnail missing on disk.")
    return FileResponse(thumb_path.open("rb"), content_type="image/png")


@login_required
def version_mesh(request: HttpRequest, slug: str, version_number: int) -> HttpResponse:
    ensure_user_library(request.user)
    project = _get_owned_project(request, slug)
    v = get_object_or_404(ProjectVersion, project=project, version_number=version_number)
    abs_dir = _abs_from_rel(v.fs_relpath)
    model_path = abs_dir / "model.3mf"
    if not model_path.exists():
        raise Http404("File missing on disk.")

    from .services.threemf import extract_first_mesh

    mesh, err = extract_first_mesh(model_path)
    if err:
        return JsonResponse({"ok": False, "error": err}, status=422)
    return JsonResponse({"ok": True, "mesh": mesh})
