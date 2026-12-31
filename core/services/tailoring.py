"""Resume, cover letter, keyword alignment, and application Q&A tailoring service for JobPilot."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from core.models import CandidateProfile, Job, TailoredPacket
from core.services.llm import call_llm_json, get_last_llm_error
from core.services.pdf_gen import render_packet_pdfs
from core.services.scoring import compute_keyword_coverage, extract_keywords


def _natural_list(items: list[str]) -> str:
    """Format a list as natural English with Oxford comma (e.g. 'a, b, and c')."""
    cleaned = [str(x).strip() for x in items if str(x).strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    if len(cleaned) == 2:
        return f"{cleaned[0]} and {cleaned[1]}"
    return f"{', '.join(cleaned[:-1])}, and {cleaned[-1]}"


def _dedupe_projects_against_experience(projects: list[dict[str, Any]], experience: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop any project entry whose title duplicates a company/organization already listed in Experience."""
    import re

    exp_tokens: set[str] = set()
    for role in experience or []:
        company = str(role.get("company") or "")
        # Take leading name before parentheses/punctuation (e.g., "ProjectName (project.example.com)" -> "projectname")
        lead = re.split(r"[\s(\[—–\-:|,]", company.strip(), maxsplit=1)[0].lower()
        if len(lead) >= 3 and lead not in {"the", "inc", "llc", "open"}:
            exp_tokens.add(lead)

    filtered: list[dict[str, Any]] = []
    for proj in projects or []:
        name = str(proj.get("name") or "")
        name_lead = re.split(r"[\s(\[—–\-:|,]", name.strip(), maxsplit=1)[0].lower()
        if name_lead and name_lead in exp_tokens:
            continue
        filtered.append(proj)
    return filtered


def _strip_benefits_boilerplate(text: str) -> str:
    """Remove benefits/perks/EEO sections so phrases like 'health insurance' don't trigger domain hooks."""
    cleaned = re.split(
        r"\n\s*(?:#+\s*)?(?:benefits|perks(?:\s*(?:&|and)\s*benefits)?|what we offer|why join us|compensation(?:\s*(?:&|and)\s*benefits)?|equal opportunity|eeo statement|about our benefits)\b",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    # Scrub inline benefits & software-metaphor phrases
    cleaned = re.sub(
        r"\b(?:health|medical|dental|vision|mental health)\s*(?:/|and|&|,)\s*(?:health|medical|dental|vision)\b"
        r"|\b(?:health|medical|dental|vision|mental health)\s+(?:insurance|benefits|coverage|plan|plans|stipend|days?)\b"
        r"|\b(?:data|infra(?:structure)?|backend|pipeline)\s+plumbing\b"
        r"|\b(?:software|code|ai|build)\s+factor(?:y|ies)\b"
        r"|\b(?:network|system|performance|error|debug(?:ging)?)\s+diagnostics\b"
        r"|\bself-driving\s+cars?\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _strip_em_dashes(text: str) -> str:
    """Remove em dash characters ('—') from generated text, replacing with natural punctuation."""
    if "—" not in text:
        return text
    cleaned = re.sub(r"\s*—\s*", ", ", text)
    cleaned = re.sub(r"([.,;:!?]),", r"\1", cleaned)
    cleaned = re.sub(r",\s*,+", ",", cleaned)
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def _sanitize_no_em_dashes(value: Any) -> Any:
    """Recursively strip em dashes from strings, lists, and dicts."""
    if isinstance(value, str):
        return _strip_em_dashes(value)
    if isinstance(value, list):
        return [_sanitize_no_em_dashes(item) for item in value]
    if isinstance(value, dict):
        return {k: _sanitize_no_em_dashes(v) for k, v in value.items()}
    return value


def _detect_personal_hook(job: Job, profile: CandidateProfile | None = None) -> tuple[str | None, str]:
    """Return (domain, hook_sentence) matching the candidate's `personal_hooks_json`, or (None, '')."""
    hooks = getattr(profile, "personal_hooks_json", None) if profile is not None else None
    if not isinstance(hooks, list) or not hooks:
        return None, ""

    company_and_title = f"{job.company or ''} {job.title or ''}"
    body = _strip_benefits_boilerplate(job.description_text or "")[:1000]
    sample = f"{company_and_title}\n{body}"

    for rule in hooks:
        if not isinstance(rule, dict):
            continue
        domain = str(rule.get("domain") or "").strip()
        pattern = str(rule.get("pattern") or "").strip()
        hook = str(rule.get("hook") or "").strip()
        if not domain or not hook:
            continue
        loc_bucket = str(rule.get("location_bucket") or "").strip()
        if loc_bucket and getattr(job, "location_bucket", "") == loc_bucket:
            return domain, hook
        if pattern:
            haystack = f"{sample} {job.location or ''}" if loc_bucket else sample
            try:
                if re.search(pattern, haystack, flags=re.IGNORECASE):
                    return domain, hook
            except re.error:
                continue
    return None, ""


def _cover_letter_signoff_name(profile_or_name: Any) -> str:
    """Use preferred first name from common_answers_json when set, else full_name."""
    if isinstance(profile_or_name, str):
        return profile_or_name.strip()
    full_name = (getattr(profile_or_name, "full_name", "") or "").strip()
    ca = getattr(profile_or_name, "common_answers_json", None)
    preferred_first = str(ca.get("preferred_first_name") or "").strip() if isinstance(ca, dict) else ""
    parts = [p for p in full_name.split() if p]
    if preferred_first and parts:
        return f"{preferred_first} {' '.join(parts[1:])}".strip()
    return full_name


def _build_cover_letter_opener(
    job: Job,
    profile: CandidateProfile,
    lead_company: str,
    lead_title: str,
) -> tuple[str, str]:
    """Return (opener_sentence, proof_key) from personal_note, configured hooks, or recent role."""
    manual_note = (getattr(job, "personal_note", "") or "").strip()
    if manual_note:
        if manual_note[-1] not in ".!?":
            manual_note += "."
        return manual_note, "manual"

    hook_domain, personal_hook = _detect_personal_hook(job, profile)
    if hook_domain and personal_hook:
        return (
            f"The {job.title} role at {job.company} caught my eye right away. {personal_hook}",
            f"domain:{hook_domain}",
        )

    return (
        f"Most recently as a {lead_title} at {lead_company}, I focused on building dependable "
        f"production web services, and I'd love to bring that experience to {job.company}.",
        "generic",
    )


def _bullet_relevance(bullet: str, keywords: list[str]) -> int:
    b_low = bullet.lower()
    score = 0
    for kw in keywords:
        kw_low = kw.lower()
        if kw_low in b_low:
            score += 3
        else:
            # Handle multi-word aliases like "Ruby on Rails" -> "rails"
            for tok in kw_low.replace("/", " ").split():
                if len(tok) > 2 and tok in b_low:
                    score += 1
    return score


def _clean_title(raw_title: str) -> str:
    """Return a clean role title with no appended technologies or delimiters."""
    import re

    text = str(raw_title or "").strip()
    # Drop anything after common header delimiters (e.g., "Software Engineer · Rails · AWS")
    text = re.split(r"\s*[·|•—–]\s*|\s+-\s+(?=[A-Z0-9])", text, maxsplit=1)[0].strip()
    # Drop trailing parenthetical stack lists like "(Ruby/Rails, React)"
    text = re.sub(r"\s*\([^)]*\)\s*$", "", text).strip()
    # Drop comma-separated tech tails
    text = re.split(r"\s*,\s*", text, maxsplit=1)[0].strip()
    return text or "Software Engineer"


def _build_deterministic_tailoring(job: Job, profile: CandidateProfile, job_keywords: list[str]) -> dict[str, Any]:
    """Truthfully tailor resume ordering, skills emphasis, organic summary, cover letter, and form Q&A."""
    matched = [k for k in (job.matched_keywords_json or []) if k]
    missing = [k for k in (job.missing_keywords_json or []) if k]

    # Clean role title only — never list technologies in the header/title section
    headline = _clean_title(profile.headline)

    # Reorder skills within each category so matched JD keywords appear first
    raw_skills = copy.deepcopy(profile.skills_json or {})
    tailored_skills: dict[str, list[str]] = {}
    kw_lows = {k.lower() for k in job_keywords}
    if isinstance(raw_skills, dict):
        for category, items in raw_skills.items():
            if not isinstance(items, list):
                continue
            reordered = sorted(
                [str(x) for x in items],
                key=lambda item: (
                    0 if any(k in item.lower() or item.lower() in k for k in kw_lows) else 1,
                    item.lower(),
                ),
            )
            tailored_skills[category] = reordered

    # Reorder experience bullets by relevance to JD keywords
    tailored_exp = copy.deepcopy(profile.experience_json or [])
    if isinstance(tailored_exp, list):
        for role in tailored_exp:
            bullets = role.get("bullets")
            if isinstance(bullets, list) and bullets:
                role["bullets"] = sorted(
                    bullets,
                    key=lambda b: -_bullet_relevance(str(b), job_keywords),
                )

    # Dedupe projects that already live under Experience, then sort by relevance
    raw_projects = copy.deepcopy(profile.projects_json or [])
    tailored_projects = (
        _dedupe_projects_against_experience(raw_projects, tailored_exp)
        if isinstance(raw_projects, list)
        else []
    )
    tailored_projects.sort(
        key=lambda p: -_bullet_relevance(
            f"{p.get('name', '')} {p.get('tech', '')} {p.get('description', '')}",
            job_keywords,
        )
    )

    # Pull top role details dynamically so prose stays grounded in real experience
    lead_role = tailored_exp[0] if tailored_exp else {}
    lead_title = lead_role.get("title", "Software Engineer")
    lead_company = lead_role.get("company", "a product team")
    top_bullet = ""
    if lead_role.get("bullets"):
        top_bullet = str(lead_role["bullets"][0]).rstrip(".")

    # Organic, plain-spoken summary built from the candidate's actual stack and recent role
    default_stack = profile.target_stacks[:5] if profile.target_stacks else profile.all_skills_flat()[:5]
    raw_core = matched[:5] if matched else default_stack
    core_stack = ["AI" if k == "AI / LLMs" else k for k in raw_core]
    stack_phrase = _natural_list(core_stack)
    summary_base = (profile.summary or "").strip()
    if summary_base:
        summary = summary_base
    else:
        base_title = (profile.headline or "Software Engineer").strip()
        stack_clause = f" experienced with {stack_phrase}" if stack_phrase else ""
        summary = (
            f"{base_title}{stack_clause}. "
            f"Most recently worked as a {lead_title} at {lead_company}, shipping reliable software "
            f"and partnering closely with product teams."
        )

    # Casual, short, zero-fluff deterministic cover letter fallback
    matched_prose = ["AI" if k == "AI / LLMs" else k for k in matched]
    missing_prose = ["AI" if k == "AI / LLMs" else k for k in missing]
    opener, proof_key = _build_cover_letter_opener(job, profile, lead_company, lead_title)
    variant = sum(ord(ch) for ch in f"{job.company}:{job.title}") % 3

    if matched_prose and missing_prose:
        stack_templates = [
            f"Most of my day-to-day work has been with {_natural_list(matched_prose[:4])}, and I'm comfortable ramping up quickly on {_natural_list(missing_prose[:2])}.",
            f"I've shipped plenty of production code with {_natural_list(matched_prose[:4])}, and picking up {_natural_list(missing_prose[:2])} on the job sounds straightforward.",
            f"On the tech side, I bring hands-on experience in {_natural_list(matched_prose[:4])} and enjoy getting up to speed on tools like {_natural_list(missing_prose[:2])}.",
        ]
        stack_line = stack_templates[variant]
    elif matched_prose:
        stack_templates = [
            f"Your stack lines up nicely with what I've been shipping, especially {_natural_list(matched_prose[:4])}.",
            f"Day to day I work heavily with {_natural_list(matched_prose[:4])}, so the technical side feels like a natural match.",
            f"Most of my recent production work sits right in {_natural_list(matched_prose[:4])}.",
        ]
        stack_line = stack_templates[variant]
    else:
        stack_line = f"Most of my recent work has been with {stack_phrase}."

    if top_bullet and proof_key != "generic":
        exp_line = f"At {lead_company}, I {top_bullet[0].lower() + top_bullet[1:] if len(top_bullet) > 1 else top_bullet}."
    elif proof_key == "generic":
        exp_line = "I enjoy owning features from schema design through rollout and working closely with product teams."
    else:
        exp_line = f"Most recently as a {lead_title} at {lead_company}, I focused on shipping reliable production web services."

    loc_str = (profile.location or "").strip()
    reloc_list = [str(x).strip() for x in (profile.willing_to_relocate_to or []) if str(x).strip()]
    location_line = ""
    if proof_key not in ("domain:portland", "domain:sf_bay") and loc_str:
        if job.location_bucket == "remote":
            location_line = f"I'm based in {loc_str} and enjoy working with distributed teams. "
        elif reloc_list and job.location_bucket == "sf_bay":
            location_line = f"I'm based in {loc_str} and open to relocating to {_natural_list(reloc_list[:2])} for the right fit. "
        else:
            location_line = f"I'm based in {loc_str}. "

    closings = [
        "I'd love to chat if it sounds like a good fit.",
        "Happy to walk through any of this work if you think there's a fit.",
        "If this overlaps with what you're building, I'd be glad to talk.",
    ]
    signoff_name = _cover_letter_signoff_name(profile)
    cover_letter = (
        f"Hi {job.company} team,\n\n"
        f"{opener}\n\n"
        f"{exp_line} {stack_line}\n\n"
        f"{location_line}{closings[variant]}\n\n"
        f"Best,\n"
        f"{signoff_name}"
    )

    # Draft answers for common application questions
    low_salary = max(profile.min_salary, job.salary_min or 0)
    if job.salary_max and job.salary_max > low_salary:
        salary_pref = f"${low_salary:,} - ${job.salary_max:,}"
    elif job.salary_max and job.salary_max == low_salary:
        salary_pref = f"${low_salary:,}"
    else:
        salary_pref = f"${low_salary:,}+"

    cert_note = f" ({_natural_list(profile.certifications_json[:2])})" if profile.certifications_json else ""
    ca = profile.common_answers_json if isinstance(profile.common_answers_json, dict) else {}
    location_pref = str(ca.get("location_note") or "").strip()
    if not location_pref:
        location_pref = f"Based in {loc_str}." if loc_str else "Open to remote US roles."
        if profile.prefer_remote:
            location_pref += " Prefer remote."
        if reloc_list:
            location_pref += f" Willing to relocate to {_natural_list(reloc_list[:2])} for the right role."

    tech_summary = f"Most recently {lead_title} at {lead_company}{cert_note}, working with {stack_phrase} in production."
    if top_bullet:
        tech_summary += f" Recent highlight: {top_bullet}."

    form_answers = [
        {
            "question": f"Why are you interested in {job.company} and this {job.title} role?",
            "answer": (
                f"I'm looking for a software engineering role where I can own product features from design "
                f"through production. {job.company}'s {job.title} posting aligns closely with my work in "
                f"{stack_phrase} and building dependable customer-facing systems."
            ),
        },
        {
            "question": "Briefly summarize your relevant technical experience.",
            "answer": tech_summary,
        },
        {
            "question": "Are you authorized to work in the United States? Will you require sponsorship?",
            "answer": (
                f"{profile.work_authorization.rstrip('.')}. "
                f"{'Sponsorship required.' if profile.needs_sponsorship else 'No sponsorship required.'}"
            ),
        },
        {
            "question": "Location / remote / relocation preference",
            "answer": location_pref,
        },
        {
            "question": "What are your compensation expectations?",
            "answer": salary_pref,
        },
    ]

    return {
        "tailored_headline": headline,
        "tailored_summary": summary,
        "tailored_skills_json": tailored_skills,
        "tailored_experience_json": tailored_exp,
        "tailored_projects_json": tailored_projects,
        "cover_letter_text": cover_letter,
        "emphasized_keywords_json": matched,
        "form_answers_json": form_answers,
    }


COVER_LETTER_ANGLES: dict[str, tuple[str, str]] = {
    "auto": (
        "Auto (best real connection)",
        "Find the single most genuine connection between the candidate and this company's mission, product, team, or problem. Do not summarize the resume or rattle off metrics.",
    ),
    "story": (
        "Company / mission / personal tie",
        "Lead with ONE genuine personal or values-based connection between the candidate (background, interests, or how they think about building software) and what this company, team, or mission is trying to accomplish. Skip resume recaps and never stretch a metaphor.",
    ),
    "problem": (
        "Team / product / problem-led",
        "Engage thoughtfully with ONE concrete product, user, or engineering challenge from the company site, mission page, blog, or JD, sharing how the candidate thinks about that kind of problem (at most one brief tie back to related work, no stat dumps).",
    ),
    "concise": (
        "Short & punchy",
        "Write an ultra-tight, sincere 2-paragraph note (~65 to 95 words total). One honest reason this company/team/mission resonates, zero resume recap, casual sign-off.",
    ),
}


def _brief_background_themes(experience: list[dict[str, Any]], projects: list[dict[str, Any]]) -> list[str]:
    """Return compact company/role context without bullet dumps or metric checklists."""
    items: list[str] = []
    for role in experience or []:
        if not isinstance(role, dict):
            continue
        title = str(role.get("title") or "").strip()
        company = str(role.get("company") or "").strip()
        subtitle = str(role.get("subtitle") or "").strip()
        if company:
            line = f"{company}: {title}" if title else company
            if subtitle:
                line += f" ({subtitle[:110].rstrip('.')})"
            items.append(_strip_em_dashes(line))
    for proj in projects or []:
        if not isinstance(proj, dict):
            continue
        name = str(proj.get("name") or "").strip()
        tech = str(proj.get("tech") or "").strip()
        if name:
            items.append(_strip_em_dashes(f"Project: {name} ({tech})" if tech else f"Project: {name}"))
    return items


def _pick_company_snippet(company_text: str) -> str:
    """Return one clean, informative sentence from fetched company/blog text, or empty string."""
    if not company_text:
        return ""
    for line in company_text.splitlines():
        clean = line.strip()
        if clean.startswith("[") or len(clean) < 45 or len(clean) > 220:
            continue
        if any(bad in clean.lower() for bad in ("sign in", "log in", "careers", "open roles", "cookie", "privacy")):
            continue
        return clean.rstrip(".")
    return ""


def _adjust_deterministic_cover_letter(base_text: str, company_text: str, angle: str) -> str:
    """Apply lightweight angle/company-context shaping when running in deterministic mode."""
    text = _strip_em_dashes((base_text or "").strip())
    if angle == "concise":
        parts = [p.strip() for p in text.split("\n\n") if p.strip()]
        if len(parts) >= 5:
            # Greeting + opener + compact closing + signoff
            return "\n\n".join([parts[0], parts[1], parts[-2], parts[-1]])
    return text


def generate_cover_letter(
    job: Job,
    profile: CandidateProfile | None = None,
    *,
    angle: str = "auto",
    extra_url: str = "",
    personal_note: str | None = None,
    base_cover_letter: str = "",
    tailored_projects: list[dict[str, Any]] | None = None,
    packet: TailoredPacket | None = None,
    save_to_packet: bool = True,
    render_pdf: bool = True,
    use_company_research: bool = True,
) -> dict[str, Any]:
    """Generate a company-grounded, organic cover letter in its own dedicated LLM pass.

    Returns dict with keys: cover_letter_text, mode, angle, sources, cached, llm_error.
    """
    from core.services.company_research import gather_company_context

    profile = profile or CandidateProfile.get_active()
    if profile is None:
        raise ValueError("No CandidateProfile found.")

    clean_angle = angle if angle in COVER_LETTER_ANGLES else "auto"
    _, angle_instruction = COVER_LETTER_ANGLES[clean_angle]

    if personal_note is not None:
        job.personal_note = personal_note.strip()[:400]
        job.save(update_fields=["personal_note"])

    company_ctx: dict[str, Any] = {"text": "", "sources": [], "cached": False}
    if use_company_research:
        try:
            company_ctx = gather_company_context(job, extra_url=extra_url)
        except Exception:
            company_ctx = {"text": "", "sources": [], "cached": False}

    if not base_cover_letter:
        job_keywords = extract_keywords(f"{job.title}\n{job.description_text}")
        base_cover_letter = _build_deterministic_tailoring(job, profile, job_keywords)["cover_letter_text"]

    cover_text = _adjust_deterministic_cover_letter(base_cover_letter, company_ctx["text"], clean_angle)
    mode = "deterministic"
    llm_error = ""

    hook_domain, personal_hook = _detect_personal_hook(job, profile)
    projects = (
        tailored_projects
        if tailored_projects is not None
        else _dedupe_projects_against_experience(profile.projects_json or [], profile.experience_json or [])
    )
    background_themes = _brief_background_themes(profile.experience_json or [], projects)
    signoff_name = _cover_letter_signoff_name(profile)
    examples_raw = (getattr(profile, "cover_letter_examples", "") or "").strip()
    examples_block = (
        "Real examples of the candidate's authentic voice and opening connections (study the plain-spoken "
        "clarity and human stakes; do NOT copy their sentences verbatim or turn paragraph 2 into a resume recap):\n"
        f"{examples_raw}\n"
        if examples_raw
        else ""
    )

    system_prompt = (
        "You are helping a thoughtful software engineer write a short, genuine cover letter to a specific company. "
        "The hiring manager ALREADY has the resume attached.\n"
        "Core goal:\n"
        "- Do NOT repeat or summarize the resume. Your job is to connect WHO the candidate is (their real perspective, "
        "values, background, interests, or how they think about building software) with THIS specific company, team, "
        "mission, user, or role in a meaningful, believable way.\n"
        f"{examples_block}"
        "Strict rules:\n"
        "- NO header, NO date, NO contact block, NO email/phone footer, and NO 'Re:' line. Open casually with 'Hi <Company> team,'.\n"
        "- If `job.personal_note` is non-empty, build the letter directly from it.\n"
        "- Ground the letter in something SPECIFIC about what the company believes, builds, who it serves, or what it is "
        "trying to solve (prefer `company_mission_and_blog_context`, then the company/team/role substance in `job.description`). "
        "Never recite marketing taglines verbatim.\n"
        "- Pick ONE real thread and stay with it. Depth on one sincere connection beats a checklist of facts. "
        "Do NOT cram multiple unrelated personal details into one short note.\n"
        "- NO resume recaps and NO stat-dumping: avoid rattling off bullet metrics or parenthetical tenure tags. "
        "Mention past work at most ONCE, in a single natural sentence, only if it genuinely reinforces the connection "
        "to this team, mission, or problem.\n"
        "- Only use a personal/hobby tie from `candidate.voice_and_interests` when it connects naturally without a stretch. "
        "Never force cheesy metaphors or invent product usage, fandom, or stories.\n"
        "- Angle to follow: " + angle_instruction + "\n"
        "- Mention location or relocation ONLY if the role/company location makes it relevant, in one plain phrase.\n"
        "- Keep the voice calm, direct, and grounded. Avoid performative 'AI casual' idioms and clichés: "
        "'chew on', 'right up my alley', 'caught my eye', 'stands out', 'appeals to the former', 'thrilled', "
        "'passionate', 'proven track record', 'results-driven', 'dynamic', 'leverage', 'spearheaded', 'synergy', 'delve', "
        "'tapestry', 'resonate', 'testament', 'game-changer', 'fast-paced environment', 'end to end'.\n"
        "- Do NOT label any skill or project as '(learning)' or '(in progress)'.\n"
        "- NEVER use em dashes ('—') anywhere. Use commas, periods, parentheses, or colons instead.\n"
        "- Length: ~90 to 140 words for auto/story/problem; ~65 to 95 words for concise. Vary structure naturally across companies.\n"
        f"- Close warmly (e.g., a brief 'Would love to chat.' or simple closing) and sign off with:\nBest,\n{signoff_name}\n"
        'Return a JSON object with one key: {"cover_letter_text": "<string>"}.'
    )
    user_prompt = json.dumps({
        "angle": clean_angle,
        "company_mission_and_blog_context": company_ctx["text"][:4500],
        "job": {
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "location_bucket": job.location_bucket,
            "description": (job.description_text or "")[:5500],
            "personal_note": job.personal_note,
            "personal_hook_hint_domain": hook_domain or "",
            "personal_hook_hint": personal_hook,
        },
        "candidate": {
            "cover_letter_signoff": signoff_name,
            "location": profile.location,
            "voice_and_interests": profile.voice_and_interests,
            "ai_workflow": profile.ai_workflow,
            "background_themes": background_themes,
        },
    })

    llm_result, llm_mode = call_llm_json(system_prompt, user_prompt, temperature=0.75, effort="medium")
    if llm_result and isinstance(llm_result.get("cover_letter_text"), str) and llm_result["cover_letter_text"].strip():
        cover_text = _strip_em_dashes(llm_result["cover_letter_text"].strip())
        mode = llm_mode
    else:
        llm_error = get_last_llm_error()

    target_packet = packet or (job.active_packet if save_to_packet else None)
    if save_to_packet and target_packet is not None:
        target_packet.cover_letter_text = cover_text
        target_packet.cover_letter_angle = clean_angle
        target_packet.cover_letter_sources_json = company_ctx["sources"]
        update_fields = ["cover_letter_text", "cover_letter_angle", "cover_letter_sources_json"]
        if mode != "deterministic":
            target_packet.generator_mode = mode
            update_fields.append("generator_mode")
        target_packet.save(update_fields=update_fields)
        if render_pdf:
            resume_pdf, cover_pdf = render_packet_pdfs(target_packet, profile)
            target_packet.resume_pdf_path = str(resume_pdf)
            target_packet.cover_letter_pdf_path = str(cover_pdf)
            target_packet.save(update_fields=["resume_pdf_path", "cover_letter_pdf_path"])

    return {
        "cover_letter_text": cover_text,
        "mode": mode,
        "angle": clean_angle,
        "sources": company_ctx["sources"],
        "cached": company_ctx["cached"],
        "llm_error": llm_error,
    }


def generate_tailored_packet(
    job: Job,
    profile: CandidateProfile | None = None,
    render_pdfs: bool = True,
    *,
    cover_letter_angle: str = "auto",
    extra_url: str = "",
) -> TailoredPacket:
    """Create a new versioned TailoredPacket (LLM-enhanced when configured, deterministic otherwise)."""
    profile = profile or CandidateProfile.get_active()
    if profile is None:
        raise ValueError("No CandidateProfile found. Run `python manage.py seed_jobpilot` or create one first.")

    job_keywords = extract_keywords(f"{job.title}\n{job.description_text}")

    # Measure keyword coverage before tailoring
    baseline_text = " ".join([
        profile.headline,
        profile.summary,
        " ".join(profile.all_skills_flat()),
        json.dumps(profile.experience_json),
        json.dumps(profile.projects_json),
        profile.ai_workflow,
        profile.raw_resume_text,
    ])
    coverage_before = compute_keyword_coverage(baseline_text, job_keywords)

    # Start with clean deterministic baseline (also ensures strict fallback)
    payload = _build_deterministic_tailoring(job, profile, job_keywords)
    generator_mode = "deterministic"

    # Attempt LLM polish for resume + Q&A (cover letter gets its own dedicated higher-creativity pass below)
    system_prompt = (
        "You are a sharp technical resume editor helping an engineer write natural, human-sounding applications. "
        "Tailor the candidate's summary, experience bullet ordering/phrasing, and form Q&A "
        "to align truthfully with the job description. "
        "Strict rules:\n"
        "- NEVER invent companies, degrees, metrics, or skills the candidate does not have.\n"
        "- Write organically in plain, direct English (like a real engineer, not a template).\n"
        "- Keep the summary to 2–3 sentences (~45–65 words). Use proper conjunctions ('and') instead of raw keyword lists.\n"
        "- Do NOT parrot the exact company/job title inside the resume summary (e.g., avoid 'Strong fit for Company's Role:').\n"
        "- Avoid AI clichés: 'thrilled', 'passionate', 'proven track record', 'results-driven', 'dynamic', 'leverage', 'spearheaded', 'synergy', 'fast-paced environment', or repeating 'end to end'.\n"
        "- NEVER use em dashes ('—') anywhere in any field. Use commas, periods, parentheses, or colons instead.\n"
        "- NEVER include technologies, languages, frameworks, or separators like '·' or '|' in `tailored_headline`; it must be a clean job title only (e.g., 'Software Engineer' or 'Full-Stack Software Engineer').\n"
        "- Do NOT duplicate any company or product already listed in Experience inside Projects.\n"
        "- Do NOT label any skill or project as '(learning)' or '(in progress)', or say the candidate is 'learning' Python or Django.\n"
        "- Keep phrasing concise so the full resume fits cleanly on ONE single Letter page.\n"
        "- Form Q&A rules: Keep work authorization to '<work_authorization>. No sponsorship required.' (or 'Sponsorship required.' if needed). Keep compensation expectations strictly to '$<low> - $<high>' (where low is the higher of `min_salary` or the posted floor and high is the posted max), or '$<low>+' when no range is posted, with no extra prose.\n"
        "Return a JSON object with keys: tailored_headline (string), tailored_summary (string), "
        "tailored_experience_json (array matching input shape), "
        "form_answers_json (array of {question, answer})."
    )
    user_prompt = json.dumps({
        "job": {
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "salary": job.salary_display,
            "matched_keywords": job.matched_keywords_json,
            "missing_keywords": job.missing_keywords_json,
            "description": job.description_text[:6000],
            "personal_note": job.personal_note,
        },
        "candidate": {
            "full_name": profile.full_name,
            "location": profile.location,
            "years_experience": profile.years_experience,
            "min_salary": profile.min_salary,
            "work_authorization": profile.work_authorization,
            "summary": profile.summary,
            "voice_and_interests": profile.voice_and_interests,
            "ai_workflow": profile.ai_workflow,
            "skills": profile.skills_json,
            "experience": profile.experience_json,
            "projects": payload["tailored_projects_json"],
            "certifications": profile.certifications_json,
        },
    })
    llm_result, mode_label = call_llm_json(system_prompt, user_prompt, temperature=0.35, effort="low")
    if llm_result:
        generator_mode = mode_label
        if isinstance(llm_result.get("tailored_headline"), str) and llm_result["tailored_headline"].strip():
            payload["tailored_headline"] = _clean_title(llm_result["tailored_headline"])[:255]
        if isinstance(llm_result.get("tailored_summary"), str) and llm_result["tailored_summary"].strip():
            payload["tailored_summary"] = llm_result["tailored_summary"].strip()
        if isinstance(llm_result.get("tailored_experience_json"), list) and llm_result["tailored_experience_json"]:
            subtitle_map = {
                str(r.get("company", "")).strip().lower(): str(r.get("subtitle", "")).strip()
                for r in (profile.experience_json or [])
                if isinstance(r, dict) and r.get("subtitle")
            }
            for role in llm_result["tailored_experience_json"]:
                if isinstance(role, dict) and not role.get("subtitle"):
                    key = str(role.get("company", "")).strip().lower()
                    if key in subtitle_map:
                        role["subtitle"] = subtitle_map[key]
            payload["tailored_experience_json"] = llm_result["tailored_experience_json"]
            # Re-verify no Experience entry sneaks into Projects
            payload["tailored_projects_json"] = _dedupe_projects_against_experience(
                payload["tailored_projects_json"], payload["tailored_experience_json"]
            )
        if isinstance(llm_result.get("form_answers_json"), list) and llm_result["form_answers_json"]:
            payload["form_answers_json"] = llm_result["form_answers_json"]

    # Dedicated company-grounded cover letter pass (no canned opener anchoring, higher creativity)
    cover_res = generate_cover_letter(
        job,
        profile,
        angle=cover_letter_angle,
        extra_url=extra_url,
        base_cover_letter=payload["cover_letter_text"],
        tailored_projects=payload["tailored_projects_json"],
        save_to_packet=False,
        render_pdf=False,
        use_company_research=True,
    )
    payload["cover_letter_text"] = cover_res["cover_letter_text"]
    if cover_res["mode"] != "deterministic":
        generator_mode = cover_res["mode"]

    # Guarantee zero em dashes in any generated text (deterministic or LLM)
    payload = _sanitize_no_em_dashes(payload)

    # Measure coverage after tailoring
    tailored_text = " ".join([
        payload["tailored_headline"],
        payload["tailored_summary"],
        json.dumps(payload["tailored_skills_json"]),
        json.dumps(payload["tailored_experience_json"]),
        json.dumps(payload["tailored_projects_json"]),
        profile.ai_workflow,
        payload["cover_letter_text"],
    ])
    coverage_after = max(coverage_before, compute_keyword_coverage(tailored_text, job_keywords))

    # Archive previous active packets for this job
    last_version = job.packets.order_by("-version").values_list("version", flat=True).first() or 0
    job.packets.filter(is_active=True).update(is_active=False)

    packet = TailoredPacket.objects.create(
        job=job,
        version=last_version + 1,
        generator_mode=generator_mode,
        is_active=True,
        tailored_headline=payload["tailored_headline"],
        tailored_summary=payload["tailored_summary"],
        tailored_skills_json=payload["tailored_skills_json"],
        tailored_experience_json=payload["tailored_experience_json"],
        tailored_projects_json=payload["tailored_projects_json"],
        cover_letter_text=payload["cover_letter_text"],
        cover_letter_angle=cover_res["angle"],
        cover_letter_sources_json=cover_res["sources"],
        keyword_match_before=coverage_before,
        keyword_match_after=coverage_after,
        emphasized_keywords_json=payload["emphasized_keywords_json"],
        form_answers_json=payload["form_answers_json"],
    )

    if render_pdfs:
        resume_pdf, cover_pdf = render_packet_pdfs(packet, profile)
        packet.resume_pdf_path = str(resume_pdf)
        packet.cover_letter_pdf_path = str(cover_pdf)
        packet.save(update_fields=["resume_pdf_path", "cover_letter_pdf_path"])

    # Advance job workflow status cleanly without regressing applied/interviewing
    if job.status in ("new", "saved"):
        job.status = "ready_to_apply"
        job.save(update_fields=["status"])

    return packet


def _build_deterministic_open_ended_answer(
    job: Job,
    profile: CandidateProfile,
    question: str,
    company_text: str,
    extra_notes: str = "",
) -> str:
    """Draft a grounded answer without an LLM key using the candidate's profile and company context."""
    q_low = (question or "").lower()
    hook_domain, personal_hook = _detect_personal_hook(job, profile)

    company_hint = _pick_company_snippet(company_text)
    exp = profile.experience_json if isinstance(profile.experience_json, list) else []
    lead_role = exp[0] if exp else {}
    lead_company = str(lead_role.get("company") or "my last team").strip()
    lead_bullets = lead_role.get("bullets") if isinstance(lead_role.get("bullets"), list) else []
    top_bullet = _strip_em_dashes(str(lead_bullets[0]).rstrip(".")) if lead_bullets else ""
    projects = _dedupe_projects_against_experience(profile.projects_json or [], exp)
    top_project = projects[0] if projects else {}
    proj_name = str(top_project.get("name") or "").strip()
    proj_desc = _strip_em_dashes(str(top_project.get("description") or "").rstrip("."))
    voice_first_sentence = ""
    if (profile.voice_and_interests or "").strip():
        voice_first_sentence = re.split(r"(?<=[.!?])\s+", profile.voice_and_interests.strip(), maxsplit=1)[0].rstrip(".")

    if extra_notes.strip():
        lead = extra_notes.strip()
        if lead[-1] not in ".!?":
            lead += "."
    elif re.search(r"\b(ai|agent|llm|workflow|tool|automate|cursor|claude)\b", q_low):
        wf = (profile.ai_workflow or "").strip().rstrip(".")
        if wf:
            lead = (
                f"I treat AI coding tools as force multipliers rather than autopilot. In practice, I "
                f"{wf[0].lower() + wf[1:] if len(wf) > 1 else wf}."
            )
        else:
            lead = "I use AI tools thoughtfully to accelerate prototyping and testing while reviewing architecture and every diff closely."
    elif re.search(r"\b(why|excite|interest|draw|mission|product|company|here)\b", q_low) and hook_domain and personal_hook:
        lead = personal_hook
    elif re.search(r"\b(proud|built|project|ship|accomplish|complex|challenge|hardest|scale|problem)\b", q_low):
        if proj_name and proj_desc:
            lead = f"One project I'm proud of is {proj_name}. {proj_desc}."
        elif top_bullet:
            lead = f"At {lead_company}, I {top_bullet[0].lower() + top_bullet[1:] if len(top_bullet) > 1 else top_bullet}."
        else:
            lead = f"Most recently at {lead_company}, I focused on building reliable, maintainable production software."
    elif re.search(r"\b(outside|hobby|hobbies|fun|free time|interest|yourself|who are you|unique|background|story)\b", q_low):
        lead = f"{voice_first_sentence}." if voice_first_sentence else f"I'm a software engineer most recently at {lead_company}, focused on shipping dependable software."
    elif top_bullet:
        lead = f"At {lead_company}, I {top_bullet[0].lower() + top_bullet[1:] if len(top_bullet) > 1 else top_bullet}."
    else:
        lead = (profile.summary or f"I'm a software engineer focused on building straightforward, reliable software.").strip()

    tail = ""
    if re.search(r"\b(why|excite|interest|company|team|role|here|mission|blog)\b", q_low):
        if company_hint:
            tail = f" Reading about {job.company} (especially {company_hint[:110].rstrip('.,;')}) made this {job.title} role stand out as a natural match."
        else:
            tail = f" That mindset is a big part of why the {job.title} role at {job.company} stood out to me."
    elif company_hint and re.search(r"\b(build|scale|product|engineering|approach)\b", q_low):
        tail = f" That maps closely to how {job.company} approaches its work."

    return _strip_em_dashes((lead + tail).strip())


def generate_open_ended_answer(
    job: Job,
    profile: CandidateProfile | None,
    question: str,
    *,
    extra_url: str = "",
    extra_notes: str = "",
    packet: TailoredPacket | None = None,
    save_to_packet: bool = True,
) -> dict[str, Any]:
    """Generate an organic, grounded answer to an abstract/open-ended application question.

    Pulls public company marketing material and engineering blog excerpts when available,
    blends them with the candidate's real experience, interests, and writing voice, and
    strictly avoids AI clichés and em dashes.
    """
    from core.services.company_research import gather_company_context

    profile = profile or CandidateProfile.get_active()
    if profile is None:
        raise ValueError("No CandidateProfile configured.")
    q_clean = _strip_em_dashes((question or "").strip())
    if not q_clean:
        raise ValueError("Please paste a question first.")

    company_ctx = gather_company_context(job, extra_url=extra_url)
    answer = _build_deterministic_open_ended_answer(job, profile, q_clean, company_ctx["text"], extra_notes=extra_notes)
    mode = "deterministic"

    system_prompt = (
        "You are helping a real software engineer write an organic, human-sounding answer to an open-ended "
        "job application question.\n"
        "Strict rules:\n"
        "- Write in first person, matching the candidate's voice: direct, warm, conversational, grounded, no fluff.\n"
        "- Draw naturally from the candidate's background, experience, projects, interests, and personality.\n"
        "- Weave in real specifics from the job description, company marketing material, or engineering blog ONLY when "
        "they genuinely connect to the question (never recite taglines verbatim or force name-drops).\n"
        "- NEVER invent personal experiences, products the candidate used, metrics, degrees, or employers.\n"
        "- Avoid AI clichés: 'thrilled', 'passionate', 'proven track record', 'leverage', 'synergy', 'delve', "
        "'tapestry', 'resonate', 'testament', 'fast-paced environment', 'game-changer'.\n"
        "- NEVER use em dashes ('—'). Use commas, periods, parentheses, or colons instead.\n"
        "- Keep it concise and readable: typically 2 to 4 natural sentences (~55 to 120 words) unless the question clearly asks for more detail.\n"
        'Return a JSON object with one key: {"answer": "<string>"}.'
    )
    user_prompt = json.dumps({
        "question": q_clean,
        "candidate_angle_note": extra_notes.strip(),
        "job": {
            "company": job.company,
            "title": job.title,
            "location": job.location,
            "description": (job.description_text or "")[:4500],
            "personal_note": job.personal_note,
        },
        "company_and_engineering_blog_context": company_ctx["text"][:3500],
        "candidate": {
            "name": _cover_letter_signoff_name(profile),
            "years_experience": profile.years_experience,
            "summary": profile.summary,
            "voice_and_interests": profile.voice_and_interests,
            "ai_workflow": profile.ai_workflow,
            "experience": profile.experience_json,
            "projects": profile.projects_json,
            "certifications": profile.certifications_json,
        },
    })
    llm_result, llm_mode = call_llm_json(system_prompt, user_prompt)
    if llm_result and isinstance(llm_result.get("answer"), str) and llm_result["answer"].strip():
        answer = _strip_em_dashes(llm_result["answer"].strip())
        mode = llm_mode

    saved_packet = packet or job.active_packet
    if save_to_packet:
        if saved_packet is None:
            saved_packet = generate_tailored_packet(job, profile, render_pdfs=False)
        qa_list = list(saved_packet.form_answers_json or [])
        entry = {
            "question": q_clean,
            "answer": answer,
            "custom": True,
            "mode": mode,
            "sources": company_ctx["sources"],
        }
        replaced = False
        for i, existing in enumerate(qa_list):
            if str(existing.get("question") or "").strip().lower() == q_clean.lower():
                qa_list[i] = entry
                replaced = True
                break
        if not replaced:
            qa_list.append(entry)
        saved_packet.form_answers_json = qa_list
        saved_packet.save(update_fields=["form_answers_json"])

    return {
        "question": q_clean,
        "answer": answer,
        "mode": mode,
        "sources": company_ctx["sources"],
        "cached": company_ctx["cached"],
    }

