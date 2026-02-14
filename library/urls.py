from django.urls import path

from . import views


app_name = "library"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("settings/", views.user_settings, name="user_settings"),
    path("projects/<slug:slug>/open/<slug:slicer_id>/", views.project_open_latest_in_slicer, name="project_open_latest_in_slicer"),
    path("projects/", views.project_list, name="project_list"),
    path("projects/new/", views.project_new, name="project_new"),
    path("projects/<slug:slug>/", views.project_detail, name="project_detail"),
    path("projects/<slug:slug>/edit/", views.project_edit, name="project_edit"),
    path("projects/<slug:slug>/delete/", views.project_delete, name="project_delete"),
    path("projects/<slug:slug>/upload/", views.project_upload, name="project_upload"),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/",
        views.version_detail,
        name="version_detail",
    ),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/download/",
        views.version_download,
        name="version_download",
    ),
    path(
        "projects/<slug:slug>/versions/<int:version_number>/open/<slug:slicer_id>/",
        views.version_open_in_slicer,
        name="version_open_in_slicer",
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
