from __future__ import annotations

from django.contrib.auth import get_user_model
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse


User = get_user_model()


def is_setup_complete() -> bool:
    return User.objects.filter(is_superuser=True).exists()


class SetupRequiredMiddleware:
    """
    Redirect all requests to /setup/ until an initial superuser exists.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Allow setup and admin static assets during setup.
        path = request.path or "/"
        setup_path = reverse("library:setup")

        allow_prefixes = (
            setup_path,
            "/static/",
            "/admin/",
            "/accounts/",
        )

        if not is_setup_complete() and not path.startswith(allow_prefixes):
            return redirect("library:setup")

        return self.get_response(request)
