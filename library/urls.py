from django.urls import path

from . import views


app_name = "library"

urlpatterns = [
    path("setup/", views.setup, name="setup"),
    path("", views.dashboard, name="dashboard"),
    path("settings/", views.user_settings, name="user_settings"),
    path("projects/", views.project_list, name="project_list"),
    path("projects/new/", views.project_new, name="project_new"),
    path("projects/<slug:slug>/", views.project_detail, name="project_detail"),
    path("projects/<slug:slug>/edit/", views.project_edit, name="project_edit"),
    path("projects/<slug:slug>/delete/", views.project_delete, name="project_delete"),
    path("projects/<slug:slug>/upload/", views.project_upload, name="project_upload"),
    path("projects/<slug:slug>/upload/modal/", views.project_upload_modal, name="project_upload_modal"),
    path("projects/<slug:slug>/versions/<int:version_number>/", views.version_detail, name="version_detail"),
    path("projects/<slug:slug>/versions/<int:version_number>/edit/", views.version_edit, name="version_edit"),
    path("projects/<slug:slug>/versions/<int:version_number>/delete/", views.version_delete, name="version_delete"),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/download/",
        views.version_download,
        name="version_download",
    ),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/download/stl/",
        views.version_download_stl,
        name="version_download_stl",
    ),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/thumbnail/",
        views.version_thumbnail,
        name="version_thumbnail",
    ),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/mesh/",
        views.version_mesh,
        name="version_mesh",
    ),
]
