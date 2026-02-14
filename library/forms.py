from __future__ import annotations

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password


User = get_user_model()


class UserSettingsForm(forms.Form):
    email = forms.EmailField(required=False)
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)


class ProjectReadmeForm(forms.Form):
    readme = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 14, "placeholder": "# README\n\nNotes, printer settings, links…"}),
        help_text="Stored on disk as README.md in the project folder.",
    )


class ProjectCreateForm(forms.Form):
    title = forms.CharField(max_length=255)
    group_id = forms.ChoiceField(required=False)
    slug = forms.SlugField(max_length=128, required=False, help_text="Optional. Defaults to a slugified title.")
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    tags = forms.CharField(required=False, help_text="Comma-separated tags.")
    file = forms.FileField(required=False)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def __init__(self, *args, groups=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "No group")] + [(str(g.id), g.title) for g in (groups or [])]
        self.fields["group_id"].choices = choices

    def clean_group_id(self):
        v = (self.cleaned_data.get("group_id") or "").strip()
        return int(v) if v else None

    def clean_file(self):
        f = self.cleaned_data.get("file")
        if not f:
            return None
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".3mf"):
            raise forms.ValidationError("Only .3mf files are supported in MVP.")
        return f


class ProjectEditForm(forms.Form):
    title = forms.CharField(max_length=255)
    group_id = forms.ChoiceField(required=False)
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    tags = forms.CharField(required=False, help_text="Comma-separated tags.")

    def __init__(self, *args, groups=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "No group")] + [(str(g.id), g.title) for g in (groups or [])]
        self.fields["group_id"].choices = choices

    def clean_group_id(self):
        v = (self.cleaned_data.get("group_id") or "").strip()
        return int(v) if v else None


class VersionUploadForm(forms.Form):
    file = forms.FileField()
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def clean_file(self):
        f = self.cleaned_data["file"]
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".3mf"):
            raise forms.ValidationError("Only .3mf files are supported in MVP.")
        return f


class GroupCreateForm(forms.Form):
    title = forms.CharField(max_length=255)
    slug = forms.SlugField(max_length=128, required=False, help_text="Optional. Defaults to a slugified title.")
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class SetupSuperuserForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField(required=False)
    password1 = forms.CharField(widget=forms.PasswordInput)
    password2 = forms.CharField(widget=forms.PasswordInput)

    def clean_username(self):
        u = (self.cleaned_data.get("username") or "").strip()
        if not u:
            raise forms.ValidationError("Username is required.")
        if User.objects.filter(username=u).exists():
            raise forms.ValidationError("Username already exists.")
        return u

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("password1") or ""
        p2 = cleaned.get("password2") or ""
        if p1 != p2:
            raise forms.ValidationError("Passwords do not match.")
        # Enforce Django password validators.
        validate_password(p1, user=None)
        return cleaned
