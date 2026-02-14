from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db.models.signals import post_save
from django.dispatch import receiver

from .services.storage import ensure_user_library


User = get_user_model()


@receiver(post_save, sender=User)
def _ensure_user_library(sender, instance, created: bool, **kwargs) -> None:
    if created:
        # Create DB row + FS folders.
        ensure_user_library(instance)
