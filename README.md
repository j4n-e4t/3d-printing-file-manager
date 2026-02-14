# 3MF Library Manager

Self-hosted, filesystem-first `.3mf` project/version manager (Paperless/Immich-style) built with Django + HTMX.

## Dev Setup (macOS/Linux)

Prereqs:
- Python 3.9+
- `uv` installed

Create env + install deps:
```bash
uv venv
source .venv/bin/activate
uv sync
```

Create a `.env` (or export env vars):
```bash
cp .env.example .env
```

Init DB + admin:
```bash
mkdir -p var/library
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Rebuild DB from filesystem manifests:
```bash
python manage.py scan_library --rebuild
```

## Notes
- Files on disk under `LIBRARY_ROOT` are the source of truth.
- A Project contains multiple CAD files, and each CAD file contains multiple versions.
- DB is a cache/index and can be rebuilt via `scan_library`.
