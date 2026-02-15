from __future__ import annotations

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password


User = get_user_model()


class UserSettingsForm(forms.Form):
    email = forms.EmailField(required=False)
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)

class ProjectCreateForm(forms.Form):
    title = forms.CharField(max_length=255)
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    tags = forms.CharField(required=False, help_text="Comma-separated tags.")
    file_3mf = forms.FileField(required=False)
    file_stl = forms.FileField(required=False)

    def clean_file_3mf(self):
        f = self.cleaned_data.get("file_3mf")
        if not f:
            return None
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".3mf"):
            raise forms.ValidationError("Only .3mf files are supported in MVP.")
        return f

    def clean_file_stl(self):
        f = self.cleaned_data.get("file_stl")
        if not f:
            return None
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".stl"):
            raise forms.ValidationError("Only .stl files are supported.")
        return f

    def clean(self):
        cleaned = super().clean()
        f3 = cleaned.get("file_3mf")
        fstl = cleaned.get("file_stl")
        if fstl and not f3:
            raise forms.ValidationError("Upload a .3mf as the primary file; STL is optional alongside it.")
        return cleaned


class ProjectEditForm(forms.Form):
    title = forms.CharField(max_length=255)
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    tags = forms.CharField(required=False, help_text="Comma-separated tags.")


class VersionUploadForm(forms.Form):
    file_3mf = forms.FileField()
    file_stl = forms.FileField(required=False)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def clean_file_3mf(self):
        f = self.cleaned_data["file_3mf"]
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".3mf"):
            raise forms.ValidationError("Only .3mf files are supported in MVP.")
        return f

    def clean_file_stl(self):
        f = self.cleaned_data.get("file_stl")
        if not f:
            return None
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".stl"):
            raise forms.ValidationError("Only .stl files are supported.")
        return f


class VersionEditForm(forms.Form):
    file_3mf = forms.FileField(required=False)
    file_stl = forms.FileField(required=False)
    remove_stl = forms.BooleanField(required=False)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def clean_file_3mf(self):
        f = self.cleaned_data.get("file_3mf")
        if not f:
            return None
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".3mf"):
            raise forms.ValidationError("Only .3mf files are supported in MVP.")
        return f

    def clean_file_stl(self):
        f = self.cleaned_data.get("file_stl")
        if not f:
            return None
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".stl"):
            raise forms.ValidationError("Only .stl files are supported.")
        return f

    def clean(self):
        cleaned = super().clean()
        # If user uploads a new STL, it implies keeping STL regardless of checkbox.
        if cleaned.get("file_stl") is not None:
            cleaned["remove_stl"] = False
        return cleaned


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
