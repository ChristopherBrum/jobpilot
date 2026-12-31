"""Safe, cached fetcher for public company marketing pages and engineering blogs.

Used to ground open-ended / abstract application Q&A answers in real company context
without ever bypassing login walls, CAPTCHAs, or anti-bot protections.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from django.conf import settings

CACHE_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
HTTP_TIMEOUT = 7.0
MAX_CONTEXT_CHARS = 3500
USER_AGENT = "JobPilot/1.0 (personal job search assistant)"

_ATS_HOSTS = (
    "greenhouse.io",
    "ashbyhq.com",
    "lever.co",
    "smartrecruiters.com",
    "workable.com",
    "remoteok.com",
    "remotive.com",
    "arbeitnow.com",
    "news.ycombinator.com",
    "linkedin.com",
)


def _is_company_site(url: str) -> bool:
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return False
    host = (urlparse(raw).netloc or "").lower()
    if (
        not host
        or host in ("localhost", "127.0.0.1", "example.com", "example.org", "example.net")
        or host.startswith(("localhost:", "127.0.0.1:"))
        or host.endswith((".example.com", ".example.org", ".example.net"))
    ):
        return False
    return not any(h in host for h in _ATS_HOSTS)


def _root_origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _cache_path(company_name: str, key_extra: str = "") -> Path:
    cache_dir = Path(settings.DATA_DIR) / "company_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", (company_name or "company").lower()).strip("-")[:48] or "company"
    digest = hashlib.sha256(f"{company_name}|{key_extra}".encode("utf-8")).hexdigest()[:10]
    return cache_dir / f"{slug}_{digest}.json"


def _extract_readable_text(raw_html: str, max_chars: int = 1600) -> str:
    """Extract clean readable text (title, meta description, headings, paragraphs) from HTML."""
    if not raw_html:
        return ""
    parts: list[str] = []

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
    if title_m:
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", title_m.group(1)))).strip()
        if t and "just a moment" not in t.lower() and "attention required" not in t.lower():
            parts.append(t)

    meta_m = re.search(
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
        raw_html,
        flags=re.IGNORECASE,
    )
    if not meta_m:
        meta_m = re.search(
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description["\']',
            raw_html,
            flags=re.IGNORECASE,
        )
    if meta_m:
        desc = html.unescape(meta_m.group(1)).strip()
        if desc:
            parts.append(desc)

    cleaned = re.sub(
        r"<(script|style|noscript|svg|nav|footer|header|form)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for m in re.finditer(r"<(h[1-3]|p|li)[^>]*>(.*?)</\1>", cleaned, flags=re.IGNORECASE | re.DOTALL):
        txt = html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))
        txt = re.sub(r"\s+", " ", txt).strip()
        if len(txt) < 35:
            continue
        if any(skip in txt.lower() for skip in ("cookie", "privacy policy", "all rights reserved", "enable javascript")):
            continue
        if txt not in parts:
            parts.append(txt)
        if sum(len(p) for p in parts) >= max_chars:
            break

    return "\n".join(parts)[:max_chars].strip()


def _discover_engineering_blog_links(base_url: str, raw_html: str) -> list[str]:
    """Discover likely engineering/tech blog URLs linked from the company's public site."""
    found: list[str] = []
    base_host = (urlparse(base_url).netloc or "").lower().removeprefix("www.")
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', raw_html, flags=re.IGNORECASE | re.DOTALL):
        href = (m.group(1) or "").strip()
        label = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip().lower()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        full = urljoin(base_url, href)
        if not _is_company_site(full):
            continue
        parsed = urlparse(full)
        host_low = (parsed.netloc or "").lower()
        path_low = (parsed.path or "").lower()
        # Keep only same-brand domains/subdomains
        if base_host and base_host not in host_low:
            continue
        is_eng_blog = (
            "engineering" in host_low
            or "engineering" in path_low
            or "engineering blog" in label
            or "tech blog" in label
            or (path_low.rstrip("/").endswith("/blog") and ("blog" in label or "engineering" in label))
        )
        if is_eng_blog and full not in found:
            found.append(full)
        if len(found) >= 3:
            break
    return found


def _discover_about_mission_links(base_url: str, raw_html: str) -> list[str]:
    """Discover public About / Mission / Values / Company pages linked from the site."""
    found: list[str] = []
    base_host = (urlparse(base_url).netloc or "").lower().removeprefix("www.")
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', raw_html, flags=re.IGNORECASE | re.DOTALL):
        href = (m.group(1) or "").strip()
        label = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip().lower()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        full = urljoin(base_url, href)
        if not _is_company_site(full):
            continue
        parsed = urlparse(full)
        host_low = (parsed.netloc or "").lower()
        path_low = (parsed.path or "").lower().rstrip("/")
        if base_host and base_host not in host_low:
            continue
        is_about = (
            path_low in ("/about", "/about-us", "/company", "/mission", "/values", "/culture", "/story")
            or label in ("about", "about us", "our mission", "mission", "values", "our story", "company")
        )
        if is_about and full not in found:
            found.append(full)
        if len(found) >= 2:
            break
    return found


def _looks_blocked(status_code: int, text: str) -> bool:
    if status_code >= 400:
        return True
    head = (text or "")[:1200].lower()
    return any(tok in head for tok in ("just a moment...", "cf-turnstile", "challenges.cloudflare.com", "verify you are human"))


def _fetch_html(client: httpx.Client, url: str) -> str:
    try:
        resp = client.get(url)
        if _looks_blocked(resp.status_code, resp.text):
            return ""
        ctype = (resp.headers.get("content-type") or "").lower()
        if ctype and "html" not in ctype and "text" not in ctype:
            return ""
        return resp.text[:350_000]
    except Exception:
        return ""


def _infer_candidate_urls(job: Any, extra_url: str = "") -> tuple[list[str], str]:
    """Return (explicit_or_primary_urls, homepage_origin) for a job."""
    explicit: list[str] = []
    if extra_url and _is_company_site(extra_url):
        explicit.append(extra_url.strip())

    source = getattr(job, "source", None)
    site_url = (getattr(source, "website_url", "") or "").strip() if source is not None else ""
    job_url = (getattr(job, "url", "") or "").strip()

    homepage = ""
    if _is_company_site(site_url):
        homepage = _root_origin(site_url)
        if site_url not in explicit:
            explicit.append(site_url)
        if homepage not in explicit:
            explicit.append(homepage)
    elif _is_company_site(job_url):
        homepage = _root_origin(job_url)
        if homepage not in explicit:
            explicit.append(homepage)

    return explicit[:3], homepage


def gather_company_context(
    job: Any,
    *,
    extra_url: str = "",
    use_cache: bool = True,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch and cache concise company marketing + mission/about + engineering blog excerpts.

    Returns dict: {"text": str, "sources": [{"label": str, "url": str}], "cached": bool}
    """
    company = (getattr(job, "company", "") or "").strip()
    cache_file = _cache_path(company, (extra_url or "").strip())

    if use_cache and cache_file.exists():
        try:
            age = time.time() - cache_file.stat().st_mtime
            if age < CACHE_TTL_SECONDS:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "text" in data and "sources" in data:
                    data["cached"] = True
                    return data
        except Exception:
            pass

    urls, homepage = _infer_candidate_urls(job, extra_url=extra_url)
    if not urls:
        return {"text": "", "sources": [], "cached": False}

    snippets: list[str] = []
    sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    discovered_blogs: list[str] = []
    discovered_about: list[str] = []

    owns_client = client is None
    http_client = client or httpx.Client(
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )
    try:
        for u in urls:
            if u in seen_urls:
                continue
            seen_urls.add(u)
            raw = _fetch_html(http_client, u)
            if not raw:
                continue
            excerpt = _extract_readable_text(raw, max_chars=1300)
            if excerpt:
                label = "Provided Page" if (extra_url and u == extra_url.strip()) else ("Careers / Marketing" if u != homepage else "Company Site")
                snippets.append(f"[{label}: {u}]\n{excerpt}")
                sources.append({"label": label, "url": u})
            if not discovered_blogs:
                discovered_blogs.extend(_discover_engineering_blog_links(u, raw))
            if not discovered_about:
                discovered_about.extend(_discover_about_mission_links(u, raw))
            if sum(len(s) for s in snippets) >= MAX_CONTEXT_CHARS:
                break

        # Probe up to 1-2 About / Mission pages so letters connect to team & values
        about_candidates = list(discovered_about)
        if not about_candidates and homepage:
            about_candidates = [f"{homepage}/about", f"{homepage}/mission"]
        for au in about_candidates[:1]:
            if au in seen_urls or sum(len(s) for s in snippets) >= MAX_CONTEXT_CHARS:
                continue
            seen_urls.add(au)
            raw = _fetch_html(http_client, au)
            if not raw:
                continue
            excerpt = _extract_readable_text(raw, max_chars=1200)
            if excerpt:
                snippets.append(f"[About / Mission: {au}]\n{excerpt}")
                sources.append({"label": "About / Mission", "url": au})

        # Probe up to 2 discovered engineering/blog pages (or common /blog /engineering paths)
        blog_candidates = list(discovered_blogs)
        if not blog_candidates and homepage:
            blog_candidates = [f"{homepage}/blog", f"{homepage}/engineering"]
        for bu in blog_candidates[:2]:
            if bu in seen_urls or sum(len(s) for s in snippets) >= MAX_CONTEXT_CHARS:
                continue
            seen_urls.add(bu)
            raw = _fetch_html(http_client, bu)
            if not raw:
                continue
            excerpt = _extract_readable_text(raw, max_chars=1200)
            if excerpt:
                snippets.append(f"[Engineering / Blog: {bu}]\n{excerpt}")
                sources.append({"label": "Engineering / Blog", "url": bu})
    finally:
        if owns_client:
            http_client.close()

    combined = "\n\n".join(snippets)[:MAX_CONTEXT_CHARS].strip()
    result = {"text": combined, "sources": sources, "cached": False}

    if use_cache and combined:
        try:
            cache_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return result
