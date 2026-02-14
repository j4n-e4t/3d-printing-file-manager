from __future__ import annotations

from django import forms


class UserSettingsForm(forms.Form):
    email = forms.EmailField(required=False)
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)


class ProjectCreateForm(forms.Form):
    title = forms.CharField(max_length=255)
    slug = forms.SlugField(max_length=128, required=False, help_text="Optional. Defaults to a slugified title.")
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    tags = forms.CharField(required=False, help_text="Comma-separated tags.")


class ProjectEditForm(forms.Form):
    title = forms.CharField(max_length=255)
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    tags = forms.CharField(required=False, help_text="Comma-separated tags.")


class VersionUploadForm(forms.Form):
    file = forms.FileField()
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def clean_file(self):
        f = self.cleaned_data["file"]
        name = (getattr(f, "name", "") or "").lower()
        if not name.endswith(".3mf"):
            raise forms.ValidationError("Only .3mf files are supported in MVP.")
        return f
