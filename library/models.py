from __future__ import annotations

from django.conf import settings
from django.db import models


class UserLibrary(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    # Derived, not user-editable; relative to LIBRARY_ROOT.
    root_relpath = models.CharField(max_length=512)

    def __str__(self) -> str:
        return f"UserLibrary(user_id={self.user_id})"


class ProjectGroup(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="project_groups")
    slug = models.SlugField(max_length=128)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "slug"], name="uniq_group_owner_slug"),
        ]
        ordering = ["title", "slug"]

    def __str__(self) -> str:
        return f"{self.owner_id}:{self.slug}"


class Project(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="projects")
    group = models.ForeignKey(ProjectGroup, on_delete=models.SET_NULL, null=True, blank=True, related_name="projects")
    slug = models.SlugField(max_length=128)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    tags = models.CharField(max_length=1024, blank=True, help_text="Comma-separated tags.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "slug"], name="uniq_project_owner_slug"),
        ]
        ordering = ["-updated_at", "-created_at"]

    def __str__(self) -> str:
        return f"{self.owner_id}:{self.slug}"


class ProjectVersion(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="versions")
    version_number = models.IntegerField()
    original_filename = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64)
    size_bytes = models.BigIntegerField()
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Relative to LIBRARY_ROOT; points to the version folder (e.g. users/<uid>/projects/<slug>/v003)
    fs_relpath = models.CharField(max_length=1024)
    thumb_relpath = models.CharField(max_length=1024, blank=True)

    extracted_json = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "version_number"], name="uniq_version_per_project"),
        ]
        ordering = ["-version_number"]

    def __str__(self) -> str:
        return f"{self.project_id}@v{self.version_number}"
