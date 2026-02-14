from django.contrib import admin

from .models import Project, ProjectGroup, ProjectVersion, UserLibrary


@admin.register(UserLibrary)
class UserLibraryAdmin(admin.ModelAdmin):
    list_display = ["user", "root_relpath"]
    search_fields = ["user__username", "root_relpath"]


@admin.register(ProjectGroup)
class ProjectGroupAdmin(admin.ModelAdmin):
    list_display = ["owner", "slug", "title", "updated_at", "created_at"]
    search_fields = ["owner__username", "slug", "title"]
    list_filter = ["created_at", "updated_at"]


class ProjectVersionInline(admin.TabularInline):
    model = ProjectVersion
    extra = 0
    fields = ["version_number", "original_filename", "sha256", "size_bytes", "created_at"]
    readonly_fields = fields
    ordering = ["-version_number"]


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["owner", "group", "slug", "title", "updated_at", "created_at"]
    search_fields = ["owner__username", "slug", "title", "tags"]
    list_filter = ["created_at", "updated_at"]
    inlines = [ProjectVersionInline]


@admin.register(ProjectVersion)
class ProjectVersionAdmin(admin.ModelAdmin):
    list_display = ["project", "version_number", "original_filename", "size_bytes", "created_at"]
    search_fields = ["project__slug", "project__title", "original_filename", "sha256", "notes"]
    list_filter = ["created_at"]

