"""Resume PDF / plain-text importer to auto-populate CandidateProfile without hand-editing JSON."""
from __future__ import annotations

import re
from typing import Any

from core.models import CandidateProfile
from core.services.llm import call_llm_json, get_last_llm_error

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}")
_LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", re.IGNORECASE)
_GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", re.IGNORECASE)


def extract_text_from_pdf(file_obj: Any) -> str:
    """Extract selectable text from an uploaded PDF file."""
    from pypdf import PdfReader

    reader = PdfReader(file_obj)
    chunks = []
    for page in reader.pages:
        chunks.append((page.extract_text() or "").strip())
    return "\n\n".join(c for c in chunks if c).strip()


def _normalize_url(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if not val.startswith(("http://", "https://")):
        return f"https://{val}"
    return val


def _regex_extract_basics(raw_text: str) -> dict[str, Any]:
    """Deterministic fallback extracting contact details and raw keywords when no LLM key is set."""
    out: dict[str, Any] = {"raw_resume_text": raw_text[:12000]}
    em = _EMAIL_RE.search(raw_text)
    if em:
        out["email"] = em.group(0)
    ph = _PHONE_RE.search(raw_text)
    if ph:
        out["phone"] = ph.group(0)
    li = _LINKEDIN_RE.search(raw_text)
    if li:
        out["linkedin_url"] = _normalize_url(li.group(0))
    gh = _GITHUB_RE.search(raw_text)
    if gh:
        out["github_url"] = _normalize_url(gh.group(0))
    return out


def parse_resume_text(raw_text: str) -> tuple[dict[str, Any], str, str]:
    """Parse raw resume text into CandidateProfile field updates.

    Returns (updates_dict, mode_label, llm_error).
    """
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise ValueError("Paste resume text or upload a readable PDF first.")

    basics = _regex_extract_basics(cleaned)
    system_prompt = (
        "Extract structured candidate profile data from the provided resume text. "
        "Strict rules:\n"
        "- NEVER invent companies, dates, metrics, degrees, skills, or URLs.\n"
        "- Keep `headline` as a clean job title only (no technologies or separators).\n"
        "- Group `skills_json` as an object mapping category name -> list of concise skill strings.\n"
        "- Return `experience_json` as a list of objects: "
        '{"title": "", "company": "", "subtitle": "", "location": "", "dates": "", "bullets": [""]}.\n'
        "- Return `projects_json` as a list of objects: "
        '{"name": "", "tech": "", "description": ""}. '
        "Do NOT duplicate any organization already listed in `experience_json` inside `projects_json`.\n"
        "- Return `education_json` as a list of objects: "
        '{"degree": "", "school": "", "dates": ""}.\n'
        "- Return `certifications_json` as a list of strings.\n"
        "- Return `target_stacks` as a list of 6 to 15 core technologies from the resume.\n"
        "- NEVER use em dashes ('—'). Use commas, colons, or plain hyphens instead.\n"
        "Return a single JSON object with keys: full_name, headline, email, phone, location, "
        "linkedin_url, github_url, portfolio_url, summary, skills_json, experience_json, "
        "projects_json, education_json, certifications_json, target_stacks."
    )
    llm_data, mode = call_llm_json(system_prompt, cleaned[:12000], temperature=0.1, effort="low")
    llm_error = get_last_llm_error() if mode == "deterministic" else ""

    updates = dict(basics)
    if isinstance(llm_data, dict):
        str_fields = (
            "full_name", "headline", "email", "phone", "location",
            "linkedin_url", "github_url", "portfolio_url", "summary",
        )
        for field in str_fields:
            val = llm_data.get(field)
            if isinstance(val, str) and val.strip():
                cleaned_val = val.strip().replace("—", ", ")
                if field in ("linkedin_url", "github_url", "portfolio_url"):
                    cleaned_val = _normalize_url(cleaned_val)
                updates[field] = cleaned_val
        if isinstance(llm_data.get("skills_json"), dict) and llm_data["skills_json"]:
            updates["skills_json"] = llm_data["skills_json"]
        for list_field in ("experience_json", "projects_json", "education_json", "certifications_json", "target_stacks"):
            val = llm_data.get(list_field)
            if isinstance(val, list) and val:
                updates[list_field] = val
    return updates, mode, llm_error


def apply_resume_import(
    profile: CandidateProfile,
    raw_text: str,
    *,
    cover_examples_text: str = "",
) -> dict[str, Any]:
    """Parse resume text and apply extracted fields to CandidateProfile safely.

    Preserves existing common_answers_json, custom_rules, voice_and_interests,
    and personal_hooks_json untouched.
    """
    updates, mode, llm_error = parse_resume_text(raw_text)
    updated_fields: list[str] = []
    for key, val in updates.items():
        if hasattr(profile, key):
            setattr(profile, key, val)
            updated_fields.append(key)

    if cover_examples_text.strip():
        profile.cover_letter_examples = cover_examples_text.strip().replace("—", ", ")
        updated_fields.append("cover_letter_examples")

    # Sync common_answers current company/title from most recent role if present
    exp = updates.get("experience_json")
    if isinstance(exp, list) and exp and isinstance(exp[0], dict):
        ca = dict(profile.common_answers_json) if isinstance(profile.common_answers_json, dict) else {}
        if exp[0].get("company"):
            ca["current_company"] = str(exp[0]["company"]).strip()
        if exp[0].get("title"):
            ca["current_title"] = str(exp[0]["title"]).strip()
        profile.common_answers_json = ca
        updated_fields.append("common_answers_json")

    profile.is_placeholder = False
    updated_fields.append("is_placeholder")
    profile.save(update_fields=sorted(set(updated_fields)))
    return {
        "mode": mode,
        "llm_error": llm_error,
        "updated_fields": sorted(set(updated_fields)),
    }
