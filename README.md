<div align="center">

# JobPilot

**Find, score, tailor, and pre-fill software engineering applications 100% locally — your data stays on your machine, and you always control the final submission.**

[![Tests](https://github.com/ChristopherBrum/jobpilot/actions/workflows/tests.yml/badge.svg)](https://github.com/ChristopherBrum/jobpilot/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Django 5](https://img.shields.io/badge/django-5.x-092E20?logo=django&logoColor=white)
![Playwright](https://img.shields.io/badge/playwright-assisted%20pre--fill-2EAD33?logo=playwright&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-1C5D49)](LICENSE)

[Features](#features) · [Screenshots](#screenshots) · [How It Works](#how-it-works) · [Quickstart](#quickstart) · [Configuration](#configuration) · [Engineering Highlights](#design--engineering-highlights)

<br>

<img src="docs/screenshots/open-roles.png" alt="JobPilot Open Roles dashboard in dark mode showing fit scores, dynamic stack chips, and 3-day NEW badges" width="100%">

</div>

---

JobPilot is a local-first **Python + Django + SQLite** workspace that turns repetitive job hunting into a calm, structured workflow. It pulls open software engineering roles from public ATS boards and APIs, scores every posting transparently against your profile, generates ATS-friendly 1-page resumes and company-grounded cover letters, pre-fills application forms in a visible browser window, and tracks your pipeline locally.

Everything stays on your machine (`.env`, `data/db.sqlite3`, PDFs, screenshots, and optional profile backups are gitignored).

## Features

| Capability | What it does |
| --- | --- |
| **Automated Job Pipeline** | Syncs public **Greenhouse**, **Lever**, **Ashby**, **SmartRecruiters**, and **Workable** boards plus free APIs (**Remotive**, **Arbeitnow**, **HN Who's Hiring**). Deduplicates roles, parses salaries, filters non-SWE and non-US postings, and hides roles older than 60 days by default (toggleable to *Any time*). |
| **Transparent 0–100 Fit Scoring** | Ranks every role across **Stack & Keywords (45)**, **Location / Remote (20)**, **Seniority & YoE (20)**, and **Salary Floor (15)**, all dynamically driven by your profile. |
| **Resume, Cover Letter & Q&A Studio** | Generates clean, single-column **1-page ATS PDFs** via Playwright Chromium (ReportLab fallback), writes company-grounded cover letters from public `/about`, `/mission`, and engineering blog pages, and drafts organic answers to open-ended questions. |
| **Pluggable AI (Optional)** | Supports **Anthropic**, **OpenAI**, and **Gemini** with automatic fallback. Runs immediately in deterministic keyword mode with no API key required. |
| **Onboarding & Visual Profile Studio** | Includes a **Setup Checklist** with a one-click **Test LLM Key** button, **Resume PDF / text auto-fill**, and repeatable visual editors for Skills, Experience, Projects, Education, and Personal Hooks. |
| **Built-in Applications Tracker** | Tracks roles across **Applied**, **Interviewing**, **Offer**, and **Rejected** directly in JobPilot and automatically removes tracked roles from your Open Roles feed. |
| **Human-in-the-Loop Pre-fill** | Opens single roles or multi-role batches in one browser window (one tab per role), fills fields/dropdowns/links, attaches tailored PDFs, detects logins and CAPTCHAs without bypassing them, and **always pauses before Submit**. |
| **Light / Dark Mode + Mobile Ready** | Warm paper light theme and dark theme persisted in `localStorage`, plus responsive mobile navigation and stacked cards. |

## Screenshots

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>Tailoring Studio &amp; Fit Breakdown</strong> (Light mode)<br>
      <sub>Transparent score breakdown, matched/missing keywords, company-grounded cover letter controls, and organic Q&amp;A drafter.</sub><br><br>
      <img src="docs/screenshots/tailoring-studio.png" alt="JobPilot Tailoring Studio showing fit score breakdown, matched keywords, and organic Q&A drafter">
    </td>
    <td width="50%" valign="top">
      <strong>Applications Tracker</strong> (Dark mode)<br>
      <sub>Uniform 3-column tracking across Applied, Interviewing, Offer, and Rejected with inline status updates, notes, and tailored PDF links.</sub><br><br>
      <img src="docs/screenshots/applications.png" alt="JobPilot Applications tracker showing uniform 3-column layout in dark mode">
    </td>
  </tr>
  <tr>
    <td colspan="2" valign="top">
      <strong>Profile Studio &amp; Setup Checklist</strong> (Light mode)<br>
      <sub>Stepped section cards with jump navigation, readiness checks, one-click LLM key testing, PDF resume auto-import, and visual editors.</sub><br><br>
      <img src="docs/screenshots/profile-setup.png" alt="JobPilot Profile page showing Setup Checklist and Resume PDF importer">
    </td>
  </tr>
</table>

<sub>*All screenshots use the built-in <code>Jordan Rivera</code> demo profile and synthetic postings.*</sub>

## 1-Click Bookmarklet

Drag **`+ Save to JobPilot`** from `/import/` to your bookmarks bar to capture postings from anywhere (LinkedIn, Wellfound, Welcome to the Jungle, or direct ATS pages) straight into JobPilot in one click:

<div align="center">
  <img src="docs/screenshots/bookmarklet-demo.gif" alt="Animated demo showing clicking the + Save to JobPilot bookmarklet on a job posting to auto-fill and score the role in JobPilot" width="90%">
</div>

## How It Works

```mermaid
flowchart LR
    A["Public ATS Boards & APIs<br/>(Greenhouse, Lever, Ashby, etc.)"] --> B["Filter & Dedupe<br/>(SWE, US, <= 60d)"]
    B --> C["Profile-Driven Scoring<br/>(0-100 Fit Score)"]
    C --> D["Tailoring Studio<br/>(1-Page PDF, Cover Letter, Q&A)"]
    D --> E["Playwright Pre-fill<br/>(Pauses Before Submit)"]
    E --> F["Applications Tracker<br/>(Applied -> Offer)"]
```

## Quickstart

### Option 1: One-command setup

```bash
git clone https://github.com/ChristopherBrum/jobpilot.git
cd jobpilot
./setup.sh
.venv/bin/python manage.py runserver
```

### Option 2: Manual setup

```bash
git clone https://github.com/ChristopherBrum/jobpilot.git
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

Open **http://127.0.0.1:8000/profile/**:
1. Review the **Setup Checklist** and click **Test LLM Key** if you added an API key to `.env`.
2. Use **Quick Setup: Import Resume (PDF or Text)** to auto-fill your profile, or edit directly using the visual editors. Saving automatically re-scores all tracked jobs.
3. Click **Sync Jobs** in the header (or run `.venv/bin/python manage.py run_pipeline`) to pull live roles.
4. Click any role to tailor your resume, regenerate cover letters with different angles/source URLs, or click **Launch Browser Pre-fill** (always pauses before Submit).
5. Want to try pre-filling safely first? Use **Test on Demo ATS** on any role to run against the built-in sandbox form at `/demo-apply/`.

## Configuration

Every setting in `.env` is optional. JobPilot runs locally in deterministic keyword mode right out of the box.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | dev fallback | Local Django secret key |
| `DJANGO_DEBUG` | `true` | Django debug mode for local use |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Allowed local hostnames |
| `DJANGO_TIME_ZONE` | `UTC` | Optional IANA timezone for displayed dates (e.g. `America/New_York`) |
| `LLM_PROVIDER` | `auto` | `auto`, `anthropic`, `openai`, `gemini`, or `none` |
| `ANTHROPIC_API_KEY` | *(empty)* | Enables Claude tailoring (`ANTHROPIC_MODEL`, default `claude-sonnet-5-6`) |
| `OPENAI_API_KEY` | *(empty)* | Enables OpenAI tailoring (`OPENAI_MODEL`, default `gpt-4o-mini`) |
| `GEMINI_API_KEY` | *(empty)* | Enables Gemini tailoring (`GEMINI_MODEL`, default `gemini-3.8-flash`) |
| `CHROME_EXECUTABLE_PATH` | *(auto-detect)* | Optional override for Chrome/Chromium binary path |

## Design & Engineering Highlights

- **Local-first privacy:** SQLite database, `.env`, generated PDFs, screenshots, and Playwright browser profile stay strictly local with zero external telemetry.
- **Resilient multi-provider LLM client:** `core/services/llm.py` supports Anthropic, OpenAI, and Gemini with ordered fallback (`anthropic -> openai -> gemini`), surfaces real API errors in the UI instead of silently swallowing them, and degrades cleanly to deterministic keyword matching when offline or unconfigured.
- **Profile-driven scoring & tailoring:** Stack bonuses, location/relocation scoring, seniority thresholds, salary floor checks, dynamic filter chips, and Open Roles summaries all adapt to each user's `CandidateProfile` with no hardcoded personal defaults.
- **Security & defensive rendering:** Untrusted HTML job descriptions pass through a stdlib allowlist sanitizer (`core/services/html_sanitize.py`) that strips `<script>`, `<iframe>`, tracking pixels, inline styles, and unsafe URL schemes.
- **Human-in-the-loop automation:** Detects authentication walls and CAPTCHAs without attempting to bypass them, and always stops prior to final form submission.
- **Automated test coverage:** 43 Django and Playwright tests covering ingestion, scoring, sanitization, PDF generation, resume import, tailoring, UI views, and form pre-filling run on every push and PR via [GitHub Actions](.github/workflows/tests.yml).

## More Details

<details>
<summary><strong>Supported Job Sources &amp; Manual Import</strong></summary>

- **Public ATS boards (no API key):** Greenhouse, Lever, Ashby, SmartRecruiters, Workable (seeded with 100+ curated boards).
- **Free job feeds:** Remotive, Arbeitnow, and HN Who's Hiring (RemoteOK connector is included but paused by default due to Cloudflare checks).
- **Manual & bulk import:** Paste board URLs in bulk on **Sources & Runs** (`/sources/`), or paste any individual posting URL/JD and grab the **`+ Save to JobPilot`** bookmarklet on **Import URL / JD** (`/import/`).
- **Current scope:** Built-in eligibility filtering currently focuses on US and remote-from-US roles.

</details>

<details>
<summary><strong>CLI Commands &amp; Cron Scheduling</strong></summary>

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

Schedule daily pipeline syncs with cron:

```cron
0 8 * * * /path/to/jobpilot/.venv/bin/python /path/to/jobpilot/manage.py run_pipeline >> /path/to/jobpilot/data/pipeline.log 2>&1
```

</details>

<details>
<summary><strong>Keeping a Private Local Profile Backup</strong></summary>

`seed_jobpilot` automatically detects and loads a gitignored `data/my_profile.json` file if present (or pass `--profile-file /path/to/profile.json`), so you can rebuild your local SQLite database without re-entering your resume, voice notes, or custom Q&A rules.

</details>

## Contributing

Issues and pull requests are welcome:
1. Fork the repo and run `./setup.sh`.
2. Make your changes and run `.venv/bin/python manage.py test core`.
3. Open a pull request describing what changed and why.

## Privacy & Responsible Use

- Your `.env`, SQLite database (`data/db.sqlite3`), generated PDFs, screenshots, browser session profile, and optional `data/my_profile.json` are gitignored and stay local.
- JobPilot never submits applications on your behalf and never attempts to bypass logins, 2FA, or CAPTCHAs.

## License

MIT. See [LICENSE](LICENSE).
