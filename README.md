# JobPilot

A local-first **Python + Django + SQLite** job-hunting pipeline, ATS keyword matcher, tailored resume and cover letter PDF studio, built-in application tracker, and human-in-the-loop Playwright pre-filler.

Everything runs on your own machine with your own data (`data/` and `.env` are gitignored).

## Features

- **Automated Job Pipeline (`core/services/pipeline.py`)**
  - Pulls open software engineering roles from public ATS boards (**Greenhouse**, **Lever**, **Ashby**) and free job APIs (**Remotive**, **Arbeitnow**, **HN Who's Hiring**, plus optional API-key boards).
  - Filters out non-SWE roles, non-US roles (currently focused on US and remote-from-US eligibility), and poor seniority fits, deduplicates across sources, parses salary ranges, and hides postings older than 60 days by default (toggleable to Any time).
  - Supports **bulk ATS board import** and a **1-click bookmarklet** on **Sources & Runs** (`/sources/`) plus **manual URL / job description import** (`/import/`) for roles found on LinkedIn, Wellfound, or anywhere else.
- **Transparent Fit Scoring (`core/services/scoring.py`)**
  - Ranks every role 0 to 100 across **Stack & Keywords (45)**, **Location / Remote (20)**, **Seniority Fit (20)**, and **Salary Floor (15)**.
  - Surfaces matched keywords and missing/growth keywords on every posting.
- **Resume, Cover Letter & Form Q&A Tailoring (`core/services/tailoring.py`)**
  - Keeps resumes cleanly formatted to a single page, avoids duplicating roles between Experience and Projects, and omits AI tells like em dashes.
  - Uses a dedicated company-grounded cover letter pass that reads public `/about`, `/mission`, homepage, and engineering blog pages to connect your real background, interests, and writing samples to each company.
  - **Pluggable LLM support (`core/services/llm.py`)**: set `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or `GEMINI_API_KEY` in `.env` for AI tailoring (with automatic fallback between providers), or run immediately in deterministic keyword mode with no key required.
  - Exports clean, single-column **ATS-friendly PDFs** with selectable text via Playwright Chromium (with a ReportLab fallback).
- **Onboarding & Profile Studio (`/profile/`)**
  - **Setup Checklist** shows readiness for your profile, LLM API key (with a one-click **Test LLM Key** button), Playwright Chromium, and active job sources.
  - **Resume PDF / Plain-Text Importer** auto-fills your contact info, summary, skills, experience, projects, education, and certifications while preserving custom Q&A rules and personal notes.
  - **Structured Visual Editors** for Skills, Experience, Projects, Education, and Personal Hooks (with raw JSON tucked under an expandable advanced panel).
- **Built-in Application Tracker (`/applications/`)**
  - Tracks roles across **Applied**, **Interviewing**, **Offer**, and **Rejected** directly inside JobPilot and automatically excludes already-applied roles from your Open Roles feed.
- **Human-in-the-Loop Playwright Pre-fill (`core/services/applier.py`)**
  - Opens single postings or batches of roles in **one browser window with separate tabs**, fills identity, experience, links, dropdowns, and saved Q&A rules, attaches each role's tailored PDFs, saves a verification screenshot, **detects logins/CAPTCHAs without trying to bypass them**, and **always pauses before Submit**.
  - Includes a safe local sandbox form at `/demo-apply/` to test pre-filling end-to-end without touching real employers.
- **Toggleable Light / Dark Mode**
  - Header theme toggle persisted in `localStorage` with automatic `prefers-color-scheme` detection.

## Quickstart

### Option 1: One-command setup

```bash
git clone <your-repo-url> jobpilot
cd jobpilot
./setup.sh
.venv/bin/python manage.py runserver
```

### Option 2: Manual setup

```bash
git clone <your-repo-url> jobpilot
cd jobpilot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium

cp .env.example .env
python manage.py migrate
python manage.py seed_jobpilot
python manage.py runserver
```

Then open **http://127.0.0.1:8000/profile/**:
1. Review the **Setup Checklist** and click **Test LLM Key** if you added an API key to `.env`.
2. Use **Quick Setup: Import Resume (PDF or Text)** to auto-fill your profile (or edit directly with the visual editors). Saving automatically re-scores every tracked job.
3. Click **Sync Jobs** in the header (or run `.venv/bin/python manage.py run_pipeline`) to pull live roles.
4. Open any role to tailor your resume, regenerate cover letters with different angles/source URLs, or click **Launch Browser Pre-fill** (always pauses before Submit).

### Optional: Keeping a private local backup of your profile

`seed_jobpilot` automatically detects and loads a gitignored `data/my_profile.json` file if present (or pass `--profile-file /path/to/profile.json`), so you can wipe and rebuild your local database without re-entering your resume or personal notes.

## CLI Commands

```bash
# Run the job discovery pipeline
.venv/bin/python manage.py run_pipeline

# Pre-fill a single application in a visible browser (pauses before Submit)
.venv/bin/python manage.py apply_job <JOB_ID> --headed

# Pre-fill multiple selected roles in one browser window (one tab per role)
.venv/bin/python manage.py apply_batch <JOB_ID_1> <JOB_ID_2> --headed

# Run the test suite
.venv/bin/python manage.py test core
```

## Scheduling the Pipeline

Run daily with cron:

```cron
0 8 * * * /path/to/jobpilot/.venv/bin/python /path/to/jobpilot/manage.py run_pipeline >> /path/to/jobpilot/data/pipeline.log 2>&1
```

## Privacy & Responsible Use

- Your `.env`, SQLite database (`data/db.sqlite3`), generated PDFs, screenshots, and optional `data/my_profile.json` are all gitignored and stay local.
- JobPilot never submits applications on your behalf and never attempts to bypass logins, 2FA, or CAPTCHAs.

## License

MIT — see [LICENSE](LICENSE).
