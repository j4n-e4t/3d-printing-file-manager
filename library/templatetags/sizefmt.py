from __future__ import annotations

from django import template

register = template.Library()


@register.filter(name="size_bytes")
def size_bytes(value) -> str:
    """
    Render a byte count as: "<n> bytes", "<n> kb", or "<n> mb" (base-1024).
    """
    try:
        n = int(value)
    except Exception:
        return ""

    if n < 0:
        n = 0

    kb = 1024.0
    mb = 1024.0 * 1024.0

    if n < 1024:
        return f"{n} bytes"
    if n < 1024 * 1024:
        x = n / kb
        s = f"{x:.1f}".rstrip("0").rstrip(".")
        return f"{s} kb"

    x = n / mb
    s = f"{x:.1f}".rstrip("0").rstrip(".")
    return f"{s} mb"

