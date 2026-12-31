#!/usr/bin/env bash
set -euo pipefail

echo "==> JobPilot local setup"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Error: python3 not found. Please install Python 3.11+ and try again." >&2
  exit 1
fi

"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "Error: Python 3.11+ is required (found $($PYTHON_BIN --version))." >&2
  exit 1
}

if [ ! -d ".venv" ]; then
  echo "==> Creating virtual environment (.venv)"
  "$PYTHON_BIN" -m venv .venv
fi

echo "==> Installing Python dependencies"
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

echo "==> Ensuring Playwright Chromium is installed"
.venv/bin/playwright install chromium || {
  echo "Warning: Playwright Chromium install skipped/failed. PDF export still works via ReportLab; re-run '.venv/bin/playwright install chromium' later for browser pre-fill." >&2
}

if [ ! -f ".env" ]; then
  echo "==> Creating .env from .env.example"
  cp .env.example .env
fi

echo "==> Applying database migrations"
.venv/bin/python manage.py migrate

echo "==> Seeding initial profile & public ATS job boards"
.venv/bin/python manage.py seed_jobpilot

cat <<'EOF'

Setup complete! Next steps:
  1. (Optional) Add ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY to .env
     for AI-powered resume tailoring, cover letters, and PDF auto-import.
  2. Start the dashboard:
       .venv/bin/python manage.py runserver
  3. Open http://127.0.0.1:8000/profile/ to check your Setup Checklist and
     upload your resume PDF (or edit your profile with the visual editors).
  4. Sync open roles from the top bar "Sync Jobs" button or run:
       .venv/bin/python manage.py run_pipeline

EOF
