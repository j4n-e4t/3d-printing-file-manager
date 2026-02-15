# 3MF Library Manager

Self-hosted, filesystem-first `.3mf` project/version manager (Paperless/Immich-style) built with Django + HTMX.

The database is just an index/cache. The filesystem (under `LIBRARY_ROOT`) is the source of truth and can be re-scanned.

## Quickstart (Docker)

Build:
```bash
docker build -t threemf-library-manager .
```

Run (persists DB + library on your host in `./var`):
```bash
mkdir -p var/library
docker run --rm -it \
  --name threemf \
  -p 8000:8000 \
  -v "$PWD/var:/app/var" \
  -e DJANGO_DEBUG=1 \
  -e DJANGO_SECRET_KEY=dev-secret-change-me \
  threemf-library-manager
```

Then:
```bash
docker exec -it threemf python manage.py createsuperuser
```

Open: `http://localhost:8000`

Rebuild the DB index from disk:
```bash
docker exec -it threemf python manage.py scan_library --rebuild
```

## Deploy (GHCR + Compose)

This repo includes:
- GitHub Actions workflow that builds and pushes `ghcr.io/<owner>/<repo>` on pushes to `main` and version tags.
- A sample `docker-compose.yml` that runs the published image.

Example:
```bash
mkdir -p var/library
GHCR_IMAGE=ghcr.io/<owner>/<repo>:latest docker compose up
```

## Local Dev (macOS/Linux)

Prereqs:
- Python 3.9+
- `uv`

Install deps:
```bash
uv venv
source .venv/bin/activate
uv sync
```

Configure env:
```bash
cp .env.example .env
```

Run:
```bash
mkdir -p var/library
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## Configuration (Env Vars)

- `DJANGO_SECRET_KEY`: Secret key (default: `dev-secret-change-me`)
- `DJANGO_DEBUG`: `1/true/yes` enables debug (default: `true`)
- `DJANGO_ALLOWED_HOSTS`: Comma-separated hosts (default: `localhost,127.0.0.1,3d-printing-file-manager.localhost`)
- `LIBRARY_ROOT`: Filesystem library root (default: `var/library`)
- `DB_PATH`: SQLite DB path relative to project root or absolute (default: `var/db.sqlite3`)

## Model Notes

- Files on disk under `LIBRARY_ROOT` are the source of truth.
- A Project contains multiple CAD files, and each CAD file contains multiple versions.
- DB is a cache/index and can be rebuilt via `scan_library`.
