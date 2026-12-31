"""Job ingestion pipeline connectors: Greenhouse, Lever, Ashby, Remotive, Arbeitnow, RemoteOK, HN Who's Hiring."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone as dt_timezone
from typing import Any

import httpx
from django.utils import timezone

from core.models import CandidateProfile, Job, JobSource, PipelineRun
from core.services.scoring import (
    detect_ats_type,
    is_software_engineering_role,
    is_us_eligible,
    parse_salary,
    score_job_against_profile,
    strip_html,
)

HTTP_TIMEOUT = 15.0
USER_AGENT = "JobPilot/1.0 (personal job search pipeline)"


def make_dedupe_key(company: str, title: str, url: str = "") -> str:
    """Generate a stable deduplication key across boards and re-syncs."""
    norm_company = re.sub(r"[^a-z0-9]+", "", (company or "").lower())
    norm_title = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    base = f"{norm_company}::{norm_title}"
    if len(base) > 280:
        return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]
    return base


def _parse_iso_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        # Handle milliseconds vs seconds
        ts = value / 1000.0 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(ts, tz=dt_timezone.utc)
        except (OSError, ValueError):
            return None
    s = str(value).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_timezone.utc)
        return dt
    except ValueError:
        return None


def fetch_greenhouse(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    slug = source.identifier.strip()
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    for item in data.get("jobs", []):
        title = item.get("title", "").strip()
        loc = (item.get("location") or {}).get("name", "")
        depts = [d.get("name", "") for d in item.get("departments", []) if d.get("name")]
        desc_html = item.get("content") or ""
        desc_text = strip_html(desc_html)
        abs_url = item.get("absolute_url") or f"https://boards.greenhouse.io/{slug}/jobs/{item.get('id')}"
        sal = parse_salary(desc_text, title)
        results.append({
            "external_id": str(item.get("id", "")),
            "title": title,
            "company": source.name,
            "department": ", ".join(depts)[:150],
            "location": loc,
            "url": abs_url,
            "apply_url": abs_url,
            "ats_type": "greenhouse",
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("updated_at") or item.get("first_published")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal["text"],
        })
    return results


def fetch_lever(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    slug = source.identifier.strip()
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        return []
    results: list[dict[str, Any]] = []
    for item in data:
        title = (item.get("text") or "").strip()
        cats = item.get("categories") or {}
        loc = cats.get("location") or ""
        workplace = (item.get("workplaceType") or "").strip()
        if workplace and workplace.lower() not in loc.lower():
            loc = f"{loc} ({workplace})".strip()
        desc_parts = [item.get("description") or ""]
        for lst in item.get("lists") or []:
            hdr = lst.get("text") or ""
            body = lst.get("content") or ""
            if hdr:
                desc_parts.append(f"<h3>{hdr}</h3>")
            if body:
                desc_parts.append(f"<ul>{body}</ul>")
        if item.get("additional"):
            desc_parts.append(item["additional"])
        desc_html = "\n".join(desc_parts)
        desc_text = strip_html(desc_html)
        sal_range = item.get("salaryRange") or {}
        sal_min = sal_range.get("min")
        sal_max = sal_range.get("max")
        sal_curr = sal_range.get("currency") or "USD"
        if sal_min or sal_max:
            sal = {
                "min": int(sal_min) if sal_min else None,
                "max": int(sal_max) if sal_max else None,
                "currency": sal_curr,
                "text": (
                    f"${int(sal_min):,} – ${int(sal_max):,}"
                    if (sal_min and sal_max)
                    else f"${int(sal_min or sal_max):,}"
                ),
            }
        else:
            sal = parse_salary(desc_text, title)
        apply_url = item.get("applyUrl") or item.get("hostedUrl") or ""
        results.append({
            "external_id": str(item.get("id", "")),
            "title": title,
            "company": source.name,
            "department": (cats.get("team") or cats.get("department") or "")[:150],
            "location": loc,
            "url": item.get("hostedUrl") or apply_url,
            "apply_url": apply_url,
            "ats_type": "lever",
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("createdAt")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal["text"],
        })
    return results


def fetch_ashby(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    slug = source.identifier.strip()
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    for item in data.get("jobs", []):
        title = (item.get("title") or "").strip()
        loc = item.get("location") or ""
        if item.get("isRemote") and "remote" not in loc.lower():
            loc = f"{loc} · Remote".strip(" ·")
        desc_html = item.get("descriptionHtml") or ""
        desc_text = item.get("descriptionPlain") or strip_html(desc_html)

        sal_min = sal_max = None
        sal_text = ""
        comp = item.get("compensation") or {}
        if comp.get("summaryComponents"):
            for comp_part in comp["summaryComponents"]:
                if (comp_part.get("compensationType") or "").lower() == "salary":
                    sal_min = int(comp_part["minValue"]) if comp_part.get("minValue") else None
                    sal_max = int(comp_part["maxValue"]) if comp_part.get("maxValue") else None
                    break
        if not (sal_min or sal_max) and comp.get("compensationTierSummary"):
            sal_text = str(comp["compensationTierSummary"])
            parsed = parse_salary(sal_text, "")
            sal_min, sal_max = parsed["min"], parsed["max"]
        if not (sal_min or sal_max):
            parsed = parse_salary(desc_text, title)
            sal_min, sal_max = parsed["min"], parsed["max"]
            sal_text = sal_text or parsed["text"]
        elif not sal_text:
            sal_text = f"${sal_min:,} – ${sal_max:,}" if (sal_min and sal_max) else f"${sal_min or sal_max:,}"

        job_url = item.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{item.get('id')}"
        apply_url = item.get("applyUrl") or f"{job_url}/application"
        results.append({
            "external_id": str(item.get("id", "")),
            "title": title,
            "company": source.name,
            "department": (item.get("department") or item.get("team") or "")[:150],
            "location": loc,
            "url": job_url,
            "apply_url": apply_url,
            "ats_type": "ashby",
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("publishedAt")),
            "salary_min": sal_min,
            "salary_max": sal_max,
            "salary_currency": "USD",
            "salary_text": sal_text[:150],
        })
    return results


def fetch_remotive(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    query = source.identifier.strip() or "software-dev"
    url = f"https://remotive.com/api/remote-jobs?category={query}&limit=60"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    for item in data.get("jobs", []):
        title = (item.get("title") or "").strip()
        company = (item.get("company_name") or "Unknown").strip()
        loc = item.get("candidate_required_location") or "Remote"
        if "remote" not in loc.lower():
            loc = f"Remote ({loc})"
        desc_html = item.get("description") or ""
        desc_text = strip_html(desc_html)
        sal_raw = (item.get("salary") or "").strip()
        sal = parse_salary(f"{sal_raw}\n{desc_text}", title)
        job_url = item.get("url") or ""
        results.append({
            "external_id": str(item.get("id", "")),
            "title": title,
            "company": company,
            "department": (item.get("category") or "")[:150],
            "location": loc,
            "url": job_url,
            "apply_url": job_url,
            "ats_type": detect_ats_type(job_url),
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("publication_date")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal_raw[:150] if sal_raw else sal["text"],
        })
    return results


def fetch_arbeitnow(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    url = "https://www.arbeitnow.com/api/job-board-api"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    for item in data.get("data", [])[:80]:
        title = (item.get("title") or "").strip()
        company = (item.get("company_name") or "Unknown").strip()
        loc = item.get("location") or ""
        if item.get("remote"):
            loc = f"{loc} · Remote".strip(" ·")
        desc_html = item.get("description") or ""
        desc_text = strip_html(desc_html)
        sal = parse_salary(desc_text, title)
        job_url = item.get("url") or ""
        results.append({
            "external_id": str(item.get("slug", "")),
            "title": title,
            "company": company,
            "department": ", ".join((item.get("tags") or [])[:3])[:150],
            "location": loc,
            "url": job_url,
            "apply_url": job_url,
            "ats_type": detect_ats_type(job_url),
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("created_at")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal["text"],
        })
    return results


def fetch_remoteok(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    url = "https://remoteok.com/api"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        return []
    results: list[dict[str, Any]] = []
    for item in data[1:80]:  # First item is API legal notice
        if not isinstance(item, dict) or not item.get("position"):
            continue
        title = (item.get("position") or "").strip()
        company = (item.get("company") or "Unknown").strip()
        loc = item.get("location") or "Remote"
        if "remote" not in loc.lower():
            loc = f"Remote ({loc})"
        desc_html = item.get("description") or ""
        desc_text = strip_html(desc_html)
        sal_min = int(item["salary_min"]) if item.get("salary_min") else None
        sal_max = int(item["salary_max"]) if item.get("salary_max") else None
        if sal_min or sal_max:
            sal_text = (
                f"${sal_min:,} – ${sal_max:,}"
                if (sal_min and sal_max)
                else f"${sal_min or sal_max:,}"
            )
        else:
            parsed = parse_salary(desc_text, title)
            sal_min, sal_max, sal_text = parsed["min"], parsed["max"], parsed["text"]
        job_url = item.get("apply_url") or item.get("url") or ""
        results.append({
            "external_id": str(item.get("id", "")),
            "title": title,
            "company": company,
            "department": ", ".join((item.get("tags") or [])[:4])[:150],
            "location": loc,
            "url": item.get("url") or job_url,
            "apply_url": job_url,
            "ats_type": detect_ats_type(job_url),
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("date") or item.get("epoch")),
            "salary_min": sal_min,
            "salary_max": sal_max,
            "salary_currency": "USD",
            "salary_text": sal_text[:150],
        })
    return results


def fetch_hn_hiring(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    """Fetch latest Hacker News 'Ask HN: Who is hiring?' comments via Algolia API."""
    search_url = "https://hn.algolia.com/api/v1/search_by_date?query=%22Ask+HN:+Who+is+hiring%22&tags=story,author_whoishiring&hitsPerPage=1"
    resp = client.get(search_url)
    resp.raise_for_status()
    hits = resp.json().get("hits", [])
    if not hits:
        return []
    story_id = hits[0].get("objectID")
    item_url = f"https://hn.algolia.com/api/v1/items/{story_id}"
    item_resp = client.get(item_url)
    item_resp.raise_for_status()
    children = item_resp.json().get("children", [])[:120]

    results: list[dict[str, Any]] = []
    for child in children:
        raw_html = child.get("text") or ""
        if not raw_html:
            continue
        plain = strip_html(raw_html)
        lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
        if not lines:
            continue
        header = lines[0]
        parts = [p.strip() for p in header.split("|")]
        if len(parts) < 2:
            continue
        company = parts[0][:140]
        # Heuristically identify role & location segments
        title = ""
        location = ""
        for part in parts[1:]:
            clean_part = re.split(r"(?:\s{2,}|\.\s|\$\d|we['’]re\s+looking|about\s+\d|hiring\s+)", part, maxsplit=1, flags=re.IGNORECASE)[0].strip(" ,;-")
            if not title and is_software_engineering_role(part):
                title = part[:220]
            elif clean_part and len(clean_part) <= 65 and any(k in clean_part.lower() for k in ("remote", "portland", "san francisco", "sf", "bay area", "onsite", "hybrid", "nyc", "seattle", "austin", "usa", "us only")):
                location = f"{location}, {clean_part}".strip(", ")
        if not title:
            title = parts[1][:220]
        # Filter down to roles matching user's preferred locations or wide-net stacks
        if not is_software_engineering_role(title):
            continue
        # Extract first URL in comment for application link
        url_match = re.search(r"https?://[^\s<>)\]]+", raw_html)
        hn_url = f"https://news.ycombinator.com/item?id={child.get('id')}"
        apply_url = url_match.group(0).rstrip(".,;\"'") if url_match else hn_url
        sal = parse_salary(plain, header)
        results.append({
            "external_id": str(child.get("id", "")),
            "title": title,
            "company": company,
            "department": "HN Who's Hiring",
            "location": location[:80].strip(" ,;-") or "See posting",
            "url": hn_url,
            "apply_url": apply_url,
            "ats_type": detect_ats_type(apply_url),
            "description_html": raw_html,
            "description_text": plain,
            "posted_at": _parse_iso_dt(child.get("created_at")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal["text"],
        })
    return results


def fetch_smartrecruiters(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    """Fetch public US postings from SmartRecruiters Posting API (no API key required)."""
    slug = source.identifier.strip()
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&country=us"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    detail_fetched = 0
    for item in data.get("content", []):
        if not isinstance(item, dict):
            continue
        title = (item.get("name") or "").strip()
        if not is_software_engineering_role(title):
            continue
        loc_obj = item.get("location") or {}
        city = (loc_obj.get("city") or "").strip()
        region = (loc_obj.get("region") or "").strip()
        country = (loc_obj.get("country") or "").strip().upper()
        loc = (loc_obj.get("fullLocation") or ", ".join(p for p in (city, region, country) if p) or "").strip()
        if loc_obj.get("remote") and "remote" not in loc.lower():
            loc = f"{loc} · Remote".strip(" ·")
        elif loc_obj.get("hybrid") and "hybrid" not in loc.lower():
            loc = f"{loc} (Hybrid)".strip()

        pid = str(item.get("id") or "").strip()
        ref = (item.get("ref") or "").strip()
        desc_html = ""
        apply_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}?oga=true" if pid else ""
        posting_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}" if pid else ""
        if ref and detail_fetched < 30:
            try:
                dr = client.get(ref)
                if dr.status_code == 200:
                    detail = dr.json()
                    detail_fetched += 1
                    apply_url = detail.get("applyUrl") or apply_url
                    posting_url = detail.get("postingUrl") or posting_url
                    sections = ((detail.get("jobAd") or {}).get("sections") or {})
                    parts = []
                    for sec_key in ("jobDescription", "qualifications", "additionalInformation"):
                        sec = sections.get(sec_key) or {}
                        sec_title = sec.get("title") or ""
                        sec_text = sec.get("text") or ""
                        if sec_text:
                            parts.append(f"<h3>{sec_title}</h3>\n{sec_text}" if sec_title else sec_text)
                    desc_html = "\n".join(parts)
            except Exception:
                pass
        desc_text = strip_html(desc_html)
        sal = parse_salary(desc_text, title)
        dept = (item.get("department") or {}).get("label") or (item.get("function") or {}).get("label") or ""
        results.append({
            "external_id": pid,
            "title": title,
            "company": source.name,
            "department": str(dept)[:150],
            "location": loc,
            "url": posting_url or apply_url,
            "apply_url": apply_url or posting_url,
            "ats_type": "smartrecruiters",
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("releasedDate")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal["text"],
        })
    return results


def fetch_workable(client: httpx.Client, source: JobSource) -> list[dict[str, Any]]:
    """Fetch public jobs from Workable's unauthenticated widget API."""
    slug = source.identifier.strip()
    url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    for item in data.get("jobs", []):
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        if not is_software_engineering_role(title):
            continue
        city = (item.get("city") or "").strip()
        state = (item.get("state") or "").strip()
        country = (item.get("country") or "").strip()
        loc = ", ".join(p for p in (city, state, country) if p)
        if not loc and isinstance(item.get("locations"), list) and item["locations"]:
            first_l = item["locations"][0] or {}
            loc = ", ".join(p for p in (first_l.get("city"), first_l.get("region"), first_l.get("country")) if p)
        if item.get("telecommuting") and "remote" not in loc.lower():
            loc = f"{loc} · Remote".strip(" ·")
        desc_html = item.get("description") or ""
        desc_text = strip_html(desc_html)
        sal = parse_salary(desc_text, title)
        posting_url = item.get("url") or item.get("shortlink") or ""
        apply_url = item.get("application_url") or posting_url
        results.append({
            "external_id": str(item.get("shortcode") or item.get("code") or ""),
            "title": title,
            "company": source.name,
            "department": str(item.get("department") or item.get("function") or "")[:150],
            "location": loc,
            "url": posting_url or apply_url,
            "apply_url": apply_url or posting_url,
            "ats_type": "workable",
            "description_html": desc_html,
            "description_text": desc_text,
            "posted_at": _parse_iso_dt(item.get("published_on") or item.get("created_at")),
            "salary_min": sal["min"],
            "salary_max": sal["max"],
            "salary_currency": sal["currency"],
            "salary_text": sal["text"],
        })
    return results


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workable": fetch_workable,
    "remotive": fetch_remotive,
    "arbeitnow": fetch_arbeitnow,
    "remoteok": fetch_remoteok,
    "hn_hiring": fetch_hn_hiring,
}


def run_ingestion_pipeline(source_ids: list[int] | None = None) -> PipelineRun:
    """Fetch jobs from active sources, normalize, deduplicate, filter, and score against profile."""
    profile = CandidateProfile.get_active()
    qs = JobSource.objects.filter(is_active=True).exclude(source_type="manual")
    if source_ids:
        qs = qs.filter(id__in=source_ids)
    sources = list(qs)

    run = PipelineRun.objects.create(status="running", sources_checked=len(sources))
    log: list[dict[str, Any]] = []
    total_fetched = total_added = total_updated = total_filtered = 0
    errors = 0

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True, headers=headers) as client:
        for source in sources:
            fetcher = FETCHERS.get(source.source_type)
            if not fetcher:
                continue
            src_added = src_updated = src_filtered = 0
            try:
                raw_jobs = fetcher(client, source)
                total_fetched += len(raw_jobs)
                for raw in raw_jobs:
                    if not is_software_engineering_role(raw.get("title", "")):
                        src_filtered += 1
                        total_filtered += 1
                        continue
                    if not is_us_eligible(
                        raw.get("location", ""),
                        title=raw.get("title", ""),
                        description=raw.get("description_text", ""),
                    ):
                        src_filtered += 1
                        total_filtered += 1
                        continue
                    scored = score_job_against_profile(raw, profile)
                    key = make_dedupe_key(raw.get("company", ""), raw.get("title", ""), raw.get("url", ""))
                    defaults = {
                        "source": source,
                        "external_id": raw.get("external_id", ""),
                        "title": raw["title"][:260],
                        "company": raw["company"][:180],
                        "department": raw.get("department", "")[:160],
                        "location": raw.get("location", "")[:260],
                        "remote_type": scored["remote_type"],
                        "location_bucket": scored["location_bucket"],
                        "salary_min": raw.get("salary_min"),
                        "salary_max": raw.get("salary_max"),
                        "salary_currency": raw.get("salary_currency", "USD")[:8],
                        "salary_text": raw.get("salary_text", "")[:160],
                        "meets_salary_floor": scored["meets_salary_floor"],
                        "url": raw["url"][:600],
                        "apply_url": (raw.get("apply_url") or raw["url"])[:600],
                        "ats_type": raw.get("ats_type") or detect_ats_type(raw.get("apply_url") or raw["url"]),
                        "description_html": raw.get("description_html", ""),
                        "description_text": raw.get("description_text", ""),
                        "posted_at": raw.get("posted_at"),
                        "fit_score": scored["fit_score"],
                        "score_breakdown_json": scored["score_breakdown"],
                        "matched_keywords_json": scored["matched_keywords"],
                        "missing_keywords_json": scored["missing_keywords"],
                        "stack_tags_json": scored["stack_tags"],
                        "match_summary": scored["match_summary"],
                        "is_relevant": scored["is_relevant"],
                    }
                    _, created = Job.objects.update_or_create(dedupe_key=key, defaults=defaults)
                    if created:
                        src_added += 1
                        total_added += 1
                    else:
                        src_updated += 1
                        total_updated += 1

                source.last_synced_at = timezone.now()
                source.last_status = "ok"
                source.last_error = ""
                source.jobs_found_count = src_added + src_updated
                source.save(update_fields=["last_synced_at", "last_status", "last_error", "jobs_found_count"])
                log.append({
                    "source": source.name,
                    "type": source.source_type,
                    "status": "ok",
                    "fetched": len(raw_jobs),
                    "added": src_added,
                    "updated": src_updated,
                    "filtered_out": src_filtered,
                })
            except Exception as exc:
                errors += 1
                err_msg = str(exc)[:300]
                source.last_synced_at = timezone.now()
                source.last_status = "error"
                source.last_error = err_msg
                source.save(update_fields=["last_synced_at", "last_status", "last_error"])
                log.append({
                    "source": source.name,
                    "type": source.source_type,
                    "status": "error",
                    "error": err_msg,
                })

    run.finished_at = timezone.now()
    run.jobs_fetched = total_fetched
    run.jobs_added = total_added
    run.jobs_updated = total_updated
    run.jobs_filtered_out = total_filtered
    run.summary_log = log
    if errors == 0:
        run.status = "completed"
    elif errors < len(sources):
        run.status = "partial"
    else:
        run.status = "failed"
    run.save()
    return run


def rescore_all_jobs(profile: CandidateProfile | None = None) -> int:
    """Re-score all stored jobs after CandidateProfile preferences change."""
    profile = profile or CandidateProfile.get_active()
    updated = 0
    for job in Job.objects.all():
        scored = score_job_against_profile(
            {
                "title": job.title,
                "location": job.location,
                "description_text": job.description_text,
                "salary_min": job.salary_min,
                "salary_max": job.salary_max,
            },
            profile,
        )
        job.fit_score = scored["fit_score"]
        job.score_breakdown_json = scored["score_breakdown"]
        job.matched_keywords_json = scored["matched_keywords"]
        job.missing_keywords_json = scored["missing_keywords"]
        job.stack_tags_json = scored["stack_tags"]
        job.match_summary = scored["match_summary"]
        job.meets_salary_floor = scored["meets_salary_floor"]
        job.remote_type = scored["remote_type"]
        job.location_bucket = scored["location_bucket"]
        job.is_relevant = scored["is_relevant"]
        job.save(
            update_fields=[
                "fit_score",
                "score_breakdown_json",
                "matched_keywords_json",
                "missing_keywords_json",
                "stack_tags_json",
                "match_summary",
                "meets_salary_floor",
                "remote_type",
                "location_bucket",
                "is_relevant",
            ]
        )
        updated += 1
    return updated


_ATS_ALIAS_MAP = {
    "greenhouse": "greenhouse",
    "gh": "greenhouse",
    "ashby": "ashby",
    "ashbyhq": "ashby",
    "lever": "lever",
    "smartrecruiters": "smartrecruiters",
    "sr": "smartrecruiters",
    "workable": "workable",
    "wk": "workable",
}

_SKIP_SLUGS = {"", "api", "v0", "v1", "embed", "j", "jobs", "postings", "posting-api", "boards"}


def _slug_to_display_name(slug: str) -> str:
    cleaned = re.sub(r"[-_]+", " ", (slug or "").strip())
    return cleaned.title() if cleaned else "Company"


def _default_board_url(source_type: str, slug: str) -> str:
    if source_type == "greenhouse":
        return f"https://job-boards.greenhouse.io/{slug}"
    if source_type == "ashby":
        return f"https://jobs.ashbyhq.com/{slug}"
    if source_type == "lever":
        return f"https://jobs.lever.co/{slug}"
    if source_type == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{slug}"
    if source_type == "workable":
        return f"https://apply.workable.com/{slug}/"
    return ""


def parse_board_entry(raw_line: str) -> tuple[str, str, str, str] | None:
    """Parse one bulk-import line into (name, source_type, slug, website_url) or None.

    Supports:
    - Full ATS board or job URLs (Greenhouse, Ashby, Lever, SmartRecruiters, Workable)
    - Shorthand: `greenhouse:stripe`, `ashby:linear`, `lever:wealthfront`, `sr:Canva`, `wk:huggingface`
    - Optional display name prefix: `Acme Corp | https://boards.greenhouse.io/acme`
    """
    from urllib.parse import urlparse

    line = (raw_line or "").strip()
    if not line or line.startswith("#"):
        return None

    custom_name = ""
    target = line
    if "|" in line:
        left, right = line.split("|", 1)
        if left.strip() and right.strip():
            custom_name = left.strip()[:160]
            target = right.strip()

    source_type = ""
    slug = ""
    website_url = ""

    # 1. Shorthand `provider:slug` (not http:// / https://)
    if re.match(r"^[a-zA-Z]+:[A-Za-z0-9_.\-]+$", target) and not target.lower().startswith(("http:", "https:")):
        prefix, rest = target.split(":", 1)
        mapped = _ATS_ALIAS_MAP.get(prefix.strip().lower())
        if mapped and rest.strip():
            source_type = mapped
            slug = rest.strip()
            website_url = _default_board_url(source_type, slug)
    else:
        # 2. Full URL parsing
        if not target.lower().startswith(("http://", "https://")):
            if any(h in target.lower() for h in ("greenhouse.io", "ashbyhq.com", "lever.co", "smartrecruiters.com", "workable.com")):
                target = "https://" + target
            else:
                return None
        parsed = urlparse(target)
        host = (parsed.netloc or "").lower().removeprefix("www.")
        segs = [s for s in (parsed.path or "").split("/") if s]

        if host in ("boards.greenhouse.io", "job-boards.greenhouse.io") and segs:
            cand = segs[0]
            if cand.lower() == "embed":
                from urllib.parse import parse_qs

                cand = (parse_qs(parsed.query).get("for") or [""])[0].strip()
            if cand.lower() not in _SKIP_SLUGS:
                source_type, slug = "greenhouse", cand
        elif host == "boards-api.greenhouse.io" and len(segs) >= 3 and segs[0] == "v1" and segs[1] == "boards":
            source_type, slug = "greenhouse", segs[2]
        elif host == "jobs.ashbyhq.com" and segs and segs[0].lower() not in _SKIP_SLUGS:
            source_type, slug = "ashby", segs[0]
        elif host == "api.ashbyhq.com" and len(segs) >= 3 and segs[0] == "posting-api" and segs[1] == "job-board":
            source_type, slug = "ashby", segs[2]
        elif host == "jobs.lever.co" and segs and segs[0].lower() not in _SKIP_SLUGS:
            source_type, slug = "lever", segs[0]
        elif host == "api.lever.co" and len(segs) >= 3 and segs[0] == "v0" and segs[1] == "postings":
            source_type, slug = "lever", segs[2]
        elif host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and segs:
            source_type, slug = "smartrecruiters", segs[0]
        elif host == "api.smartrecruiters.com" and len(segs) >= 3 and segs[0] == "v1" and segs[1] == "companies":
            source_type, slug = "smartrecruiters", segs[2]
        elif host == "apply.workable.com" and segs and segs[0].lower() not in _SKIP_SLUGS:
            source_type, slug = "workable", segs[0]
        elif host.endswith(".workable.com"):
            sub = host.removesuffix(".workable.com").strip(".")
            if sub and sub not in ("www", "apply", "api"):
                source_type, slug = "workable", sub

        if source_type and slug:
            website_url = _default_board_url(source_type, slug)

    if not source_type or not slug:
        return None

    name = custom_name or _slug_to_display_name(slug)
    return name, source_type, slug, website_url


def verify_board_live(client: httpx.Client, source_type: str, slug: str) -> tuple[bool, int]:
    """Quickly verify a public ATS board endpoint returns 200 OK with job data."""
    try:
        if source_type == "greenhouse":
            r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
            return (r.status_code == 200, len(r.json().get("jobs", [])) if r.status_code == 200 else 0)
        if source_type == "ashby":
            r = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            return (r.status_code == 200, len(r.json().get("jobs", [])) if r.status_code == 200 else 0)
        if source_type == "lever":
            r = client.get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
            data = r.json() if r.status_code == 200 else []
            return (r.status_code == 200 and isinstance(data, list), len(data) if isinstance(data, list) else 0)
        if source_type == "smartrecruiters":
            r = client.get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1&country=us")
            return (r.status_code == 200, int(r.json().get("totalFound", 0)) if r.status_code == 200 else 0)
        if source_type == "workable":
            r = client.get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=false")
            return (r.status_code == 200, len(r.json().get("jobs", [])) if r.status_code == 200 else 0)
    except Exception:
        return False, 0
    return False, 0


def bulk_import_sources(raw_text: str, *, verify_live: bool = False) -> dict[str, Any]:
    """Parse pasted ATS URLs/shorthands and create new JobSource rows safely."""
    added: list[str] = []
    existing: list[str] = []
    skipped: list[str] = []
    seen_keys: set[tuple[str, str]] = set()

    parsed_entries: list[tuple[str, str, str, str]] = []
    for raw_line in (raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parsed = parse_board_entry(line)
        if parsed is None:
            skipped.append(f"{line[:80]} (unrecognized ATS URL or format)")
            continue
        name, stype, slug, web = parsed
        key = (stype, slug.lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        parsed_entries.append((name, stype, slug, web))

    client_ctx = httpx.Client(timeout=6.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) if verify_live else None
    try:
        for name, stype, slug, web in parsed_entries:
            if JobSource.objects.filter(source_type=stype, identifier__iexact=slug).exists():
                existing.append(f"{name} ({stype}:{slug})")
                continue
            if verify_live and client_ctx is not None:
                ok, cnt = verify_board_live(client_ctx, stype, slug)
                if not ok:
                    skipped.append(f"{stype}:{slug} (board unreachable or 404)")
                    continue
                if cnt == 0:
                    skipped.append(f"{stype}:{slug} (live, 0 open jobs)")
                    continue
            JobSource.objects.create(
                name=name[:160],
                source_type=stype,
                identifier=slug[:255],
                website_url=web[:200],
                is_active=True,
            )
            added.append(f"{name} ({stype}:{slug})")
    finally:
        if client_ctx is not None:
            client_ctx.close()

    return {"added": added, "existing": existing, "skipped": skipped}

