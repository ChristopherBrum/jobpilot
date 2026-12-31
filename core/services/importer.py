"""Manual job URL / JD importer for roles found outside configured feeds."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from django.utils import timezone

from core.models import CandidateProfile, Job, JobSource
from core.services.pipeline import USER_AGENT, make_dedupe_key
from core.services.scoring import (
    detect_ats_type,
    parse_salary,
    score_job_against_profile,
    strip_html,
)


def _fetch_url_metadata(url: str) -> dict[str, str]:
    """Fetch basic title/company/description from a pasted job URL (best-effort)."""
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(timeout=12.0, follow_redirects=True, headers=headers) as client:
        # Greenhouse direct URL shortcut (supports boards. and job-boards.)
        gh_match = re.search(r"(?:job-)?boards\.greenhouse\.io/([^/]+)/jobs/(\d+)", url)
        if gh_match:
            slug, job_id = gh_match.groups()
            api = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}"
            r = client.get(api)
            if r.status_code == 200:
                data = r.json()
                return {
                    "title": data.get("title", ""),
                    "company": slug.replace("-", " ").title(),
                    "location": (data.get("location") or {}).get("name", ""),
                    "description_html": data.get("content", ""),
                    "description_text": strip_html(data.get("content", "")),
                }

        r = client.get(url)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        title_tag = soup.find("h1") or soup.find("title")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""
        # Remove scripts/styles/nav/footer
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        main = soup.find("main") or soup.find("article") or soup.body
        text = main.get_text("\n", strip=True) if main else ""
        host = urlparse(url).netloc.replace("www.", "")
        company = host.split(".")[0].replace("-", " ").title()
        return {
            "title": title[:220],
            "company": company[:140],
            "location": "",
            "description_html": "",
            "description_text": text[:20_000],
        }


def import_manual_job(
    *,
    title: str = "",
    company: str = "",
    url: str = "",
    location: str = "",
    salary_text: str = "",
    description_text: str = "",
) -> tuple[Job, bool, str]:
    """Create or update a manually imported Job and score it against the active profile.

    Returns (job, created, warning_message).
    """
    warning = ""
    desc_html = ""
    if url and (not description_text.strip() or not title.strip()):
        try:
            meta = _fetch_url_metadata(url)
            title = title.strip() or meta["title"]
            company = company.strip() or meta["company"]
            location = location.strip() or meta["location"]
            description_text = description_text.strip() or meta["description_text"]
            desc_html = meta["description_html"]
        except Exception as exc:
            warning = f"Could not auto-fetch URL ({str(exc)[:140]}). Using the text you entered."

    if not title.strip():
        raise ValueError("Please provide a job title (or a reachable job URL).")
    if not company.strip():
        company = "Unknown Company"

    source, _ = JobSource.objects.get_or_create(
        source_type="manual",
        identifier="manual-import",
        defaults={"name": "Manual Imports", "is_active": True},
    )
    sal = parse_salary(f"{salary_text}\n{description_text}", title)
    final_url = url.strip() or f"https://manual-import.local/{make_dedupe_key(company, title)}"
    raw: dict[str, Any] = {
        "title": title.strip(),
        "company": company.strip(),
        "location": location.strip(),
        "description_text": description_text.strip(),
        "salary_min": sal["min"],
        "salary_max": sal["max"],
    }
    profile = CandidateProfile.get_active()
    scored = score_job_against_profile(raw, profile)
    key = make_dedupe_key(company, title, final_url)

    job, created = Job.objects.update_or_create(
        dedupe_key=key,
        defaults={
            "source": source,
            "title": title.strip()[:260],
            "company": company.strip()[:180],
            "location": location.strip()[:260] or "Unspecified",
            "remote_type": scored["remote_type"],
            "location_bucket": scored["location_bucket"],
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": salary_text.strip()[:160] or sal["text"],
            "meets_salary_floor": scored["meets_salary_floor"],
            "url": final_url[:600],
            "apply_url": final_url[:600],
            "ats_type": detect_ats_type(final_url),
            "description_html": desc_html,
            "description_text": description_text.strip(),
            "posted_at": timezone.now(),
            "fit_score": scored["fit_score"],
            "score_breakdown_json": scored["score_breakdown"],
            "matched_keywords_json": scored["matched_keywords"],
            "missing_keywords_json": scored["missing_keywords"],
            "stack_tags_json": scored["stack_tags"],
            "match_summary": scored["match_summary"],
            "is_relevant": True,  # Manually pasted roles are always kept
        },
    )
    return job, created, warning
