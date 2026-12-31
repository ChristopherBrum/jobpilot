"""Views for JobPilot web dashboard."""
from __future__ import annotations

from pathlib import Path

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.forms import CandidateProfileForm, JobSourceForm, ManualJobImportForm
from core.models import (
    ApplicationAttempt,
    BatchApplySession,
    CandidateProfile,
    Job,
    JobSource,
    PipelineRun,
    TailoredPacket,
)
from core.services.applier import (
    launch_headed_prefill_subprocess,
    run_batch_prefill_session,
    run_prefill_session,
)
from core.services.html_sanitize import sanitize_description_html
from core.services.importer import import_manual_job
from core.services.llm import get_last_llm_error, get_llm_status
from core.services.pdf_gen import render_packet_pdfs
from core.services.pipeline import bulk_import_sources, rescore_all_jobs, run_ingestion_pipeline
from core.services.tailoring import (
    COVER_LETTER_ANGLES,
    generate_cover_letter,
    generate_open_ended_answer,
    generate_tailored_packet,
)

def _get_stack_filters(profile: CandidateProfile | None, limit: int = 8) -> list[str]:
    """Build quick-filter stack chips from the active user's profile instead of hardcoded stacks."""
    if not profile:
        return []
    candidates: list[str] = []
    if isinstance(profile.target_stacks, list) and profile.target_stacks:
        candidates.extend(str(s).strip() for s in profile.target_stacks if str(s).strip())
    elif isinstance(profile.skills_json, dict):
        for items in profile.skills_json.values():
            if isinstance(items, list):
                candidates.extend(str(s).strip() for s in items if str(s).strip())
    seen: set[str] = set()
    result: list[str] = []
    for item in candidates:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            result.append(item)
        if len(result) >= limit:
            break
    return result

DEFAULT_POSTED_WINDOW = "60"

POSTED_CHOICES = [
    ("1", "Last 24 hours"),
    ("3", "Last 3 days"),
    ("7", "Last 7 days"),
    ("14", "Last 14 days"),
    ("30", "Last 30 days"),
    ("60", "Last 60 days (default)"),
    ("all", "Any time (include older)"),
]


def _base_context() -> dict:
    profile = CandidateProfile.get_active()
    return {
        "active_profile": profile,
        "llm_status": get_llm_status(),
    }


TRACKED_APPLICATION_STATUSES = ("applied", "interviewing", "offer", "rejected")


def _build_jobs_subtitle(profile: CandidateProfile | None) -> str:
    """Build the Open Roles header subtitle dynamically from the active CandidateProfile."""
    if not profile:
        return "Ranked by fit against your profile"
    headline = (profile.headline or "Software Engineer").strip()
    parts = [f"Ranked for {headline} fit"]
    if profile.min_salary:
        parts.append(f"${profile.min_salary:,}+ floor")

    loc_items: list[str] = []
    if profile.prefer_remote:
        loc_items.append("Remote (preferred)")
    for raw_loc in (profile.preferred_locations or []):
        loc = str(raw_loc).strip()
        if not loc:
            continue
        if profile.prefer_remote and "remote" in loc.lower():
            continue
        if loc.lower() not in {x.lower() for x in loc_items}:
            loc_items.append(loc)
    if loc_items:
        parts.append(", ".join(loc_items))
    return " · ".join(parts)


def _build_location_choices(profile: CandidateProfile | None) -> list[tuple[str, str]]:
    """Build Location filter options dynamically from active profile locations."""
    choices: list[tuple[str, str]] = [("remote", "Remote")]
    seen_labels: set[str] = {"remote"}
    if profile:
        raw_locs = list(profile.preferred_locations or []) + list(profile.willing_to_relocate_to or [])
        for raw in raw_locs:
            label = str(raw).strip()
            low = label.lower()
            if not label or "remote" in low or low in seen_labels:
                continue
            seen_labels.add(low)
            if "portland" in low:
                choices.append(("portland", label))
            elif "bay area" in low or "san francisco" in low:
                choices.append(("sf_bay", label))
            else:
                city_key = label.split(",")[0].strip()
                choices.append((f"loc:{city_key}", label))
    choices.append(("other", "Other"))
    return choices


def jobs_list(request: HttpRequest) -> HttpResponse:
    """Primary filterable job discovery & application inbox."""
    from datetime import timedelta

    qs = Job.objects.select_related("source").filter(is_relevant=True)

    q = request.GET.get("q", "").strip()
    location_bucket = request.GET.get("location", "").strip()
    status_filter = request.GET.get("status", "").strip()
    salary_filter = request.GET.get("salary", "").strip()
    stack_filter = request.GET.get("stack", "").strip()
    min_score = request.GET.get("min_score", "").strip()
    raw_posted = request.GET.get("posted", "").strip()
    posted_days = raw_posted if raw_posted in dict(POSTED_CHOICES) else ("" if status_filter else DEFAULT_POSTED_WINDOW)
    hide_dismissed = request.GET.get("show_dismissed") != "1"

    if hide_dismissed and status_filter != "dismissed":
        qs = qs.exclude(status="dismissed")
    # Roles already moved into the Applications tracker stay out of default Open Roles
    if not status_filter:
        qs = qs.exclude(status__in=TRACKED_APPLICATION_STATUSES)
    if q:
        qs = qs.filter(
            Q(title__icontains=q)
            | Q(company__icontains=q)
            | Q(location__icontains=q)
            | Q(description_text__icontains=q)
        )
    if location_bucket in ("remote", "portland", "sf_bay", "other"):
        qs = qs.filter(location_bucket=location_bucket)
    elif location_bucket.startswith("loc:") and location_bucket[4:].strip():
        qs = qs.filter(location__icontains=location_bucket[4:].strip())
    if status_filter in dict(Job.STATUS_CHOICES):
        qs = qs.filter(status=status_filter)
    if salary_filter == "meets":
        qs = qs.filter(meets_salary_floor=True)
    elif salary_filter == "not_below":
        qs = qs.exclude(meets_salary_floor=False)
    elif salary_filter == "disclosed":
        qs = qs.filter(Q(salary_min__isnull=False) | Q(salary_max__isnull=False))
    if stack_filter:
        qs = qs.filter(
            Q(matched_keywords_json__icontains=stack_filter) | Q(stack_tags_json__icontains=stack_filter)
        )
    if min_score.isdigit():
        qs = qs.filter(fit_score__gte=int(min_score))
    if posted_days and posted_days != "all":
        cutoff = timezone.now() - timedelta(days=int(posted_days))
        if posted_days == DEFAULT_POSTED_WINDOW:
            qs = qs.filter(Q(posted_at__gte=cutoff) | Q(posted_at__isnull=True))
        else:
            qs = qs.filter(posted_at__gte=cutoff)

    paginator = Paginator(qs, 24)
    page_obj = paginator.get_page(request.GET.get("page"))

    all_rel = Job.objects.filter(is_relevant=True).exclude(status="dismissed")
    open_rel = all_rel.exclude(status__in=TRACKED_APPLICATION_STATUSES)
    if posted_days != "all":
        metrics_cutoff = timezone.now() - timedelta(days=int(DEFAULT_POSTED_WINDOW))
        open_rel = open_rel.filter(Q(posted_at__gte=metrics_cutoff) | Q(posted_at__isnull=True))
    last_run = PipelineRun.objects.first()
    base_ctx = _base_context()
    stack_filters = _get_stack_filters(base_ctx["active_profile"])
    if stack_filter and stack_filter.lower() not in {s.lower() for s in stack_filters}:
        stack_filters.append(stack_filter)

    ctx = {
        **base_ctx,
        "page_obj": page_obj,
        "jobs": page_obj.object_list,
        "jobs_subtitle": _build_jobs_subtitle(base_ctx["active_profile"]),
        "location_choices": _build_location_choices(base_ctx["active_profile"]),
        "metrics": {
            "total": open_rel.count(),
            "strong_fit": open_rel.filter(fit_score__gte=75).count(),
            "ready_to_apply": open_rel.filter(status="ready_to_apply").count(),
            "applied": all_rel.filter(status__in=["applied", "interviewing"]).count(),
            "active_sources": JobSource.objects.filter(is_active=True).exclude(source_type="manual").count(),
        },
        "last_run": last_run,
        "stack_filters": stack_filters,
        "status_choices": Job.STATUS_CHOICES,
        "posted_choices": POSTED_CHOICES,
        "filters": {
            "q": q,
            "location": location_bucket,
            "status": status_filter,
            "salary": salary_filter,
            "stack": stack_filter,
            "min_score": min_score,
            "posted": posted_days,
            "show_dismissed": not hide_dismissed,
        },
        "nav_active": "jobs",
    }
    return render(request, "core/jobs_list.html", ctx)


@require_POST
def trigger_pipeline(request: HttpRequest) -> HttpResponse:
    """Run the ingestion pipeline for all active sources (or a single source)."""
    source_id = request.POST.get("source_id")
    source_ids = [int(source_id)] if source_id and source_id.isdigit() else None
    run = run_ingestion_pipeline(source_ids=source_ids)
    level = messages.SUCCESS if run.status == "completed" else messages.WARNING
    messages.add_message(
        request,
        level,
        f"Pipeline run #{run.pk} ({run.status}): checked {run.sources_checked} source(s), "
        f"added {run.jobs_added} new role(s), updated {run.jobs_updated}, filtered {run.jobs_filtered_out} non-SWE.",
    )
    next_url = request.POST.get("next") or reverse("core:jobs_list")
    return redirect(next_url)


def applications_list(request: HttpRequest) -> HttpResponse:
    """Built-in tracker for submitted applications (Applied, Interviewing, Offer, Rejected)."""
    status_filter = request.GET.get("status", "").strip()
    q = request.GET.get("q", "").strip()
    base_qs = Job.objects.select_related("source").filter(status__in=TRACKED_APPLICATION_STATUSES).order_by("-applied_at", "-updated_at")
    qs = base_qs
    if status_filter in TRACKED_APPLICATION_STATUSES:
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(company__icontains=q) | Q(notes__icontains=q))

    rows = []
    for job in qs:
        rows.append({"job": job, "packet": job.active_packet})

    counts = {
        "total": base_qs.count(),
        "applied": base_qs.filter(status="applied").count(),
        "interviewing": base_qs.filter(status="interviewing").count(),
        "offer": base_qs.filter(status="offer").count(),
        "rejected": base_qs.filter(status="rejected").count(),
    }
    ctx = {
        **_base_context(),
        "rows": rows,
        "counts": counts,
        "status_filter": status_filter,
        "q": q,
        "tracker_statuses": [
            ("applied", "Applied"),
            ("interviewing", "Interviewing"),
            ("offer", "Offer"),
            ("rejected", "Rejected"),
        ],
        "nav_active": "applications",
    }
    return render(request, "core/applications.html", ctx)


def job_detail(request: HttpRequest, job_id: int) -> HttpResponse:
    """Full job detail view with scoring breakdown, tailoring studio, PDFs, Q&A, and Playwright runner."""
    job = get_object_or_404(Job.objects.select_related("source"), pk=job_id)
    packet = job.active_packet
    attempts = list(job.attempts.all()[:8])
    profile = CandidateProfile.get_active()
    ca = (profile.common_answers_json or {}) if (profile and isinstance(profile.common_answers_json, dict)) else {}
    custom_rules = ca.get("custom_rules") if isinstance(ca.get("custom_rules"), dict) else {}
    rules_norm = {str(k).rstrip("* ").strip().lower(): str(v).strip() for k, v in custom_rules.items() if str(v).strip()}
    for att in attempts:
        pending: list[str] = []
        saved_rules: list[dict[str, str]] = []
        for raw_label in (att.missing_fields_json or []):
            clean_lbl = str(raw_label or "").rstrip("* ").strip()
            key = clean_lbl.lower()
            if key in rules_norm:
                saved_rules.append({"label": str(raw_label), "answer": rules_norm[key]})
            else:
                pending.append(str(raw_label))
        att.missing_pending = pending  # type: ignore[attr-defined]
        att.missing_saved = saved_rules  # type: ignore[attr-defined]

    breakdown = job.score_breakdown_json or {}
    ctx = {
        **_base_context(),
        "job": job,
        "safe_description_html": sanitize_description_html(job.description_html),
        "packet": packet,
        "packets_history": job.packets.all()[:5],
        "attempts": attempts,
        "profile": profile,
        "status_choices": Job.STATUS_CHOICES,
        "breakdown_rows": [
            ("Stack & Keywords", breakdown.get("stack", 0), breakdown.get("stack_max", 45)),
            ("Location / Remote", breakdown.get("location", 0), breakdown.get("location_max", 20)),
            ("Seniority Fit", breakdown.get("seniority", 0), breakdown.get("seniority_max", 20)),
            ("Salary Floor", breakdown.get("salary", 0), breakdown.get("salary_max", 15)),
        ],
        "cli_command": f"python manage.py apply_job {job.pk} --headed",
        "cover_letter_angle_choices": [(k, v[0]) for k, v in COVER_LETTER_ANGLES.items()],
        "nav_active": "jobs",
    }
    return render(request, "core/job_detail.html", ctx)


@require_POST
def update_job_status(request: HttpRequest, job_id: int) -> HttpResponse:
    job = get_object_or_404(Job, pk=job_id)
    new_status = request.POST.get("status", "").strip()
    notes = request.POST.get("notes")
    updated_fields: list[str] = []
    if new_status in dict(Job.STATUS_CHOICES):
        job.status = new_status
        updated_fields.append("status")
        if new_status in ("applied", "interviewing", "offer") and not job.applied_at:
            job.applied_at = timezone.now()
            updated_fields.append("applied_at")
    if notes is not None:
        job.notes = notes
        updated_fields.append("notes")
    if updated_fields:
        job.save(update_fields=updated_fields)
        messages.success(request, f"Updated status for {job.company} — {job.title}.")
    next_url = request.POST.get("next") or reverse("core:job_detail", args=[job.pk])
    return redirect(next_url)


@require_POST
def tailor_job(request: HttpRequest, job_id: int) -> HttpResponse:
    job = get_object_or_404(Job, pk=job_id)
    if "personal_note" in request.POST:
        job.personal_note = request.POST.get("personal_note", "").strip()[:400]
        job.save(update_fields=["personal_note"])
    angle = (request.POST.get("cover_letter_angle") or "auto").strip()
    extra_url = (request.POST.get("extra_url") or "").strip()
    try:
        packet = generate_tailored_packet(job, cover_letter_angle=angle, extra_url=extra_url)
        llm_err = get_last_llm_error()
        mode_note = (
            f"AI ({packet.generator_mode})"
            if packet.generator_mode != "deterministic"
            else "deterministic keyword optimizer (add an API key in .env for LLM polish)"
        )
        messages.success(
            request,
            f"Generated Packet v{packet.version} via {mode_note}. "
            f"Keyword coverage: {packet.keyword_match_before:.0f}% → {packet.keyword_match_after:.0f}%.",
        )
        if llm_err and packet.generator_mode == "deterministic":
            messages.warning(request, f"LLM call failed and fell back to deterministic mode: {llm_err}")
    except Exception as exc:
        messages.error(request, f"Could not tailor packet: {exc}")
    return redirect(reverse("core:job_detail", args=[job.pk]) + "#tailor-studio")


@require_POST
def regenerate_cover_letter(request: HttpRequest, job_id: int) -> HttpResponse:
    """Regenerate just the cover letter with a chosen angle and optional company/blog URL."""
    job = get_object_or_404(Job, pk=job_id)
    angle = (request.POST.get("angle") or "auto").strip()
    extra_url = (request.POST.get("extra_url") or "").strip()
    personal_note = request.POST.get("personal_note")
    profile = CandidateProfile.get_active()
    packet = job.active_packet
    try:
        if packet is None:
            if personal_note is not None:
                job.personal_note = personal_note.strip()[:400]
                job.save(update_fields=["personal_note"])
            packet = generate_tailored_packet(job, profile, cover_letter_angle=angle, extra_url=extra_url)
            res = {
                "angle": packet.cover_letter_angle,
                "sources": packet.cover_letter_sources_json,
                "mode": packet.generator_mode,
                "llm_error": get_last_llm_error(),
            }
        else:
            res = generate_cover_letter(
                job,
                profile,
                angle=angle,
                extra_url=extra_url,
                personal_note=personal_note if personal_note is not None else None,
                packet=packet,
                save_to_packet=True,
                render_pdf=True,
            )
        src_count = len(res["sources"])
        src_note = f", pulled {src_count} company/blog source(s)" if src_count else ""
        mode_note = (
            f"AI ({res['mode']})"
            if res["mode"] != "deterministic"
            else "deterministic fallback (add an LLM key in .env for organic prose)"
        )
        messages.success(request, f"Regenerated cover letter ({res['angle']}) via {mode_note}{src_note}.")
        if res["llm_error"] and res["mode"] == "deterministic":
            messages.warning(request, f"LLM call failed and fell back to deterministic mode: {res['llm_error']}")
    except Exception as exc:
        messages.error(request, f"Could not regenerate cover letter: {exc}")
    return redirect(reverse("core:job_detail", args=[job.pk]) + "?tab=cover#tailor-studio")


@require_POST
def edit_packet(request: HttpRequest, packet_id: int) -> HttpResponse:
    """Allow direct editing of tailored summary/headline/cover letter and regenerate PDFs."""
    packet = get_object_or_404(TailoredPacket.objects.select_related("job"), pk=packet_id)
    profile = CandidateProfile.get_active()
    packet.tailored_headline = request.POST.get("tailored_headline", packet.tailored_headline).strip()[:260]
    packet.tailored_summary = request.POST.get("tailored_summary", packet.tailored_summary).strip()
    packet.cover_letter_text = request.POST.get("cover_letter_text", packet.cover_letter_text).strip()
    packet.save(update_fields=["tailored_headline", "tailored_summary", "cover_letter_text"])

    if profile:
        resume_pdf, cover_pdf = render_packet_pdfs(packet, profile)
        packet.resume_pdf_path = str(resume_pdf)
        packet.cover_letter_pdf_path = str(cover_pdf)
        packet.save(update_fields=["resume_pdf_path", "cover_letter_pdf_path"])

    messages.success(request, f"Saved edits and refreshed PDFs for Packet v{packet.version}.")
    return redirect(reverse("core:job_detail", args=[packet.job_id]) + "#tailor-studio")


@require_POST
def draft_open_ended_answer(request: HttpRequest, job_id: int) -> HttpResponse:
    """Draft an organic answer to an open-ended/abstract question using profile + company/blog context."""
    job = get_object_or_404(Job, pk=job_id)
    question = (request.POST.get("question") or "").strip()
    extra_url = (request.POST.get("extra_url") or "").strip()
    extra_notes = (request.POST.get("extra_notes") or "").strip()
    if not question:
        messages.warning(request, "Paste a question first before generating an answer.")
        return redirect(reverse("core:job_detail", args=[job.pk]) + "?tab=qa#tailor-studio")

    try:
        res = generate_open_ended_answer(
            job,
            CandidateProfile.get_active(),
            question,
            extra_url=extra_url,
            extra_notes=extra_notes,
            save_to_packet=True,
        )
        llm_err = get_last_llm_error()
        src_count = len(res["sources"])
        mode_note = "built-in draft (add an LLM key in .env for richer prose)" if res["mode"] == "deterministic" else res["mode"]
        src_note = f", pulled {src_count} company/blog source(s)" if src_count else ""
        messages.success(request, f"Drafted answer via {mode_note}{src_note} and saved to Form Q&A.")
        if llm_err and res["mode"] == "deterministic":
            messages.warning(request, f"LLM call failed and fell back to deterministic mode: {llm_err}")
    except ValueError as exc:
        messages.warning(request, str(exc))
    return redirect(reverse("core:job_detail", args=[job.pk]) + "?tab=qa#tailor-studio")


def packet_pdf(request: HttpRequest, packet_id: int, kind: str) -> HttpResponse:
    packet = get_object_or_404(TailoredPacket, pk=packet_id)
    if kind == "resume":
        raw_path = packet.resume_pdf_path
    elif kind == "cover":
        raw_path = packet.cover_letter_pdf_path
    else:
        raise Http404("Unknown document kind.")
    if not raw_path or not Path(raw_path).exists():
        raise Http404("PDF not found — regenerate the tailored packet.")
    as_attach = request.GET.get("download") == "1"
    return FileResponse(
        open(raw_path, "rb"),
        content_type="application/pdf",
        as_attachment=as_attach,
        filename=Path(raw_path).name,
    )


@require_POST
def prefill_preview(request: HttpRequest, job_id: int) -> HttpResponse:
    """Run a safe headless Playwright pre-fill dry-run (never clicks Submit!) and capture a screenshot."""
    job = get_object_or_404(Job, pk=job_id)
    packet = job.active_packet or generate_tailored_packet(job)
    use_demo = request.POST.get("target") == "demo"
    if use_demo:
        target_url = request.build_absolute_uri(reverse("core:demo_apply")) + f"?job_id={job.pk}"
    else:
        target_url = job.effective_apply_url

    attempt = run_prefill_session(
        job,
        packet,
        headed=False,
        target_url=target_url,
        interactive_wait=False,
    )
    if attempt.status in ("prefilled_paused", "blocked_captcha"):
        messages.success(
            request,
            f"Pre-fill preview captured ({len(attempt.filled_fields_json)} fields filled, paused BEFORE Submit).",
        )
    else:
        messages.warning(request, f"Pre-fill preview status: {attempt.status} — {attempt.notes}")
    return redirect(reverse("core:job_detail", args=[job.pk]) + "#apply-section")


@require_POST
def launch_browser_apply(request: HttpRequest, job_id: int) -> HttpResponse:
    """Spawn a detached visible Playwright pre-fill session (persistent profile, no terminal needed)."""
    job = get_object_or_404(Job, pk=job_id)
    if not job.active_packet:
        generate_tailored_packet(job)
    try:
        pid = launch_headed_prefill_subprocess(job_id=job.pk)
        messages.success(
            request,
            f"Launching Chromium for {job.company} (PID {pid}). Review fields, solve any CAPTCHAs, "
            "and click Submit manually — then click Mark Applied here when done.",
        )
    except Exception as exc:
        messages.error(request, f"Could not launch Playwright browser: {exc}")
    return redirect(reverse("core:job_detail", args=[job.pk]) + "#apply-section")


def attempt_screenshot(request: HttpRequest, attempt_id: int) -> HttpResponse:
    attempt = get_object_or_404(ApplicationAttempt, pk=attempt_id)
    if not attempt.screenshot_path or not Path(attempt.screenshot_path).exists():
        raise Http404("Screenshot not available.")
    return FileResponse(open(attempt.screenshot_path, "rb"), content_type="image/png")


def manual_import(request: HttpRequest) -> HttpResponse:
    import json
    from urllib.parse import urlsplit

    if request.method == "POST":
        form = ManualJobImportForm(request.POST)
        if form.is_valid():
            try:
                job, created, warning = import_manual_job(**form.cleaned_data)
                action = "Imported" if created else "Updated"
                msg = f"{action} {job.title} @ {job.company} (fit score: {job.fit_score}/100)."
                if warning:
                    messages.warning(request, f"{msg} {warning}")
                else:
                    messages.success(request, msg)
                return redirect("core:job_detail", job_id=job.pk)
            except ValueError as exc:
                messages.error(request, str(exc))
    else:
        initial = {
            "url": (request.GET.get("url") or "").strip(),
            "title": (request.GET.get("title") or "").strip()[:260],
            "company": (request.GET.get("company") or "").strip()[:180],
            "location": (request.GET.get("location") or "").strip()[:260],
            "salary_text": (request.GET.get("salary") or "").strip()[:160],
        }
        form = ManualJobImportForm(initial={k: v for k, v in initial.items() if v})

    import_endpoint = request.build_absolute_uri(reverse("core:manual_import"))
    # Strip any query string from the bookmarklet target base
    ep_parts = urlsplit(import_endpoint)
    base_import_url = f"{ep_parts.scheme}://{ep_parts.netloc}{ep_parts.path}"
    bookmarklet_js = (
        "javascript:(function(){"
        f"var base={json.dumps(base_import_url)};"
        "var h=document.querySelector('h1');"
        "var t=((h&&h.innerText)||document.title||'').replace(/\\s+/g,' ').trim().slice(0,180);"
        "var u=location.href;"
        "var q='?url='+encodeURIComponent(u)+(t?'&title='+encodeURIComponent(t):'');"
        "window.open(base+q,'_blank');"
        "})();"
    )

    return render(
        request,
        "core/manual_import.html",
        {
            **_base_context(),
            "form": form,
            "bookmarklet_js": bookmarklet_js,
            "base_import_url": base_import_url,
            "nav_active": "import",
        },
    )


def sources_view(request: HttpRequest) -> HttpResponse:
    form = JobSourceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        src = form.save()
        messages.success(request, f"Added source: {src.name} ({src.get_source_type_display()}).")
        return redirect("core:sources")

    sources = JobSource.objects.exclude(source_type="manual").order_by("-is_active", "source_type", "name")
    runs = PipelineRun.objects.all()[:12]
    return render(
        request,
        "core/sources.html",
        {**_base_context(), "form": form, "sources": sources, "runs": runs, "nav_active": "sources"},
    )


@require_POST
def bulk_import_sources_view(request: HttpRequest) -> HttpResponse:
    """Parse pasted ATS board URLs or shorthand lines and add new JobSource entries."""
    raw_text = request.POST.get("boards_text") or ""
    verify_live = request.POST.get("verify_live") == "1"
    if not raw_text.strip():
        messages.warning(request, "Paste at least one ATS board URL or shorthand line.")
        return redirect("core:sources")

    result = bulk_import_sources(raw_text, verify_live=verify_live)
    parts = [f"Added {len(result['added'])} board(s)"]
    if result["existing"]:
        parts.append(f"{len(result['existing'])} already configured")
    if result["skipped"]:
        parts.append(f"{len(result['skipped'])} skipped")
    summary = ", ".join(parts) + "."
    if result["added"]:
        messages.success(request, summary)
    else:
        messages.warning(request, summary)
    if result["skipped"]:
        preview = "; ".join(result["skipped"][:5])
        extra = f" (+{len(result['skipped']) - 5} more)" if len(result["skipped"]) > 5 else ""
        messages.info(request, f"Skipped: {preview}{extra}")
    return redirect("core:sources")


@require_POST
def toggle_source(request: HttpRequest, source_id: int) -> HttpResponse:
    src = get_object_or_404(JobSource, pk=source_id)
    src.is_active = not src.is_active
    src.save(update_fields=["is_active"])
    state = "enabled" if src.is_active else "paused"
    messages.success(request, f"{src.name} {state}.")
    return redirect("core:sources")


@require_POST
def delete_source(request: HttpRequest, source_id: int) -> HttpResponse:
    src = get_object_or_404(JobSource, pk=source_id)
    name = src.name
    src.delete()
    messages.success(request, f"Removed source: {name}.")
    return redirect("core:sources")


def _detect_browser_executable() -> str | None:
    """Return system Chrome/Chromium path or a Playwright-installed Chromium binary path."""
    import os
    from pathlib import Path
    from core.services.pdf_gen import _resolve_chrome_executable

    system_exe = _resolve_chrome_executable()
    if system_exe:
        return system_exe

    cache_roots = [
        Path.home() / ".cache" / "ms-playwright",
        Path.home() / "Library" / "Caches" / "ms-playwright",
    ]
    custom_root = os.getenv("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if custom_root and custom_root != "0":
        cache_roots.insert(0, Path(custom_root))
    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        cache_roots.append(Path(local_app_data) / "ms-playwright")

    for root in cache_roots:
        if not root.exists():
            continue
        for pattern in (
            "chromium-*/chrome-linux/chrome",
            "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
            "chromium-*/chrome-win/chrome.exe",
            "chromium_headless_shell-*/chrome-linux/headless_shell",
        ):
            hits = sorted(root.glob(pattern))
            if hits:
                return str(hits[-1])
    return None


def _build_setup_checklist(profile: CandidateProfile | None) -> dict:
    """Summarize local onboarding readiness for /profile/ without launching heavy processes."""
    llm_status = get_llm_status()
    chrome_exe = _detect_browser_executable()
    active_sources = JobSource.objects.filter(is_active=True).count()
    profile_ready = bool(profile and not profile.is_placeholder)

    items = [
        {
            "key": "profile",
            "label": "Profile & resume customized",
            "ok": profile_ready,
            "detail": (
                f"Active profile: {profile.full_name}"
                if profile_ready
                else "Still using demo placeholder. Upload a PDF below or edit your details."
            ),
        },
        {
            "key": "llm",
            "label": "LLM API key configured",
            "ok": bool(llm_status["is_llm_live"]),
            "detail": (
                f"Using {llm_status['active']} ({llm_status['model']})"
                if llm_status["is_llm_live"]
                else "Optional, adds AI resume & cover letter tailoring. Set ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY in .env."
            ),
        },
        {
            "key": "browser",
            "label": "Chromium / Playwright ready",
            "ok": bool(chrome_exe),
            "detail": (
                f"Found browser executable: {chrome_exe}"
                if chrome_exe
                else "Run `playwright install chromium` (PDF export still works via ReportLab fallback)."
            ),
        },
        {
            "key": "sources",
            "label": "Active job sources",
            "ok": active_sources > 0,
            "detail": (
                f"{active_sources} active board(s) ready to sync."
                if active_sources > 0
                else "Add or enable ATS boards on Sources & Runs."
            ),
        },
    ]
    done_count = sum(1 for i in items if i["ok"])
    return {
        "items": items,
        "done_count": done_count,
        "total_count": len(items),
        "all_ready": done_count == len(items),
    }


def profile_view(request: HttpRequest) -> HttpResponse:
    profile = CandidateProfile.get_active() or CandidateProfile.objects.create()
    form = CandidateProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        rescored = rescore_all_jobs(updated)
        messages.success(
            request,
            f"Profile saved and {rescored} job(s) re-scored against your updated criteria (${updated.min_salary:,}+ floor).",
        )
        return redirect("core:profile")

    return render(
        request,
        "core/profile.html",
        {
            **_base_context(),
            "form": form,
            "profile": profile,
            "setup_checklist": _build_setup_checklist(profile),
            "nav_active": "profile",
        },
    )


@require_POST
def test_llm_connection(request: HttpRequest) -> HttpResponse:
    """Send a minimal JSON ping to the active LLM provider to verify API key & model access."""
    from core.services.llm import call_llm_json

    status = get_llm_status()
    if not status["is_llm_live"]:
        messages.warning(
            request,
            "No LLM API key is configured. Add ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY to .env and restart the server.",
        )
        return redirect("core:profile")

    data, mode = call_llm_json(
        "You are a health check endpoint. Reply with valid JSON only.",
        'Return exactly {"ok": true}.',
        temperature=0.0,
        effort="low",
    )
    if data and mode != "deterministic":
        messages.success(request, f"LLM connection succeeded via {mode}.")
    else:
        err = get_last_llm_error() or "No valid JSON response returned."
        messages.warning(request, f"LLM test failed: {err}")
    return redirect("core:profile")


@require_POST
def import_resume_view(request: HttpRequest) -> HttpResponse:
    """Auto-fill CandidateProfile from an uploaded resume PDF or pasted plain text."""
    from core.services.resume_import import apply_resume_import, extract_text_from_pdf

    profile = CandidateProfile.get_active() or CandidateProfile.objects.create()
    raw_text = (request.POST.get("resume_text") or "").strip()
    cover_examples = (request.POST.get("cover_letter_examples") or "").strip()
    uploaded = request.FILES.get("resume_pdf")
    if uploaded is not None:
        try:
            pdf_text = extract_text_from_pdf(uploaded)
            if pdf_text:
                raw_text = pdf_text
        except Exception as exc:
            messages.error(request, f"Could not read uploaded PDF: {exc}")
            return redirect("core:profile")

    if not raw_text:
        messages.warning(request, "Upload a PDF resume or paste your resume text first.")
        return redirect("core:profile")

    try:
        res = apply_resume_import(profile, raw_text, cover_examples_text=cover_examples)
        updated_count = rescore_all_jobs(profile)
        if res["mode"] != "deterministic":
            messages.success(
                request,
                f"Imported resume via {res['mode']} and updated {len(res['updated_fields'])} field(s). "
                f"Re-scored {updated_count} jobs.",
            )
        else:
            messages.success(
                request,
                f"Saved resume text and extracted contact info (deterministic mode — add an LLM key in .env "
                f"for full Experience/Skills/Projects parsing). Re-scored {updated_count} jobs.",
            )
            if res["llm_error"]:
                messages.warning(request, f"LLM call failed and fell back to deterministic parsing: {res['llm_error']}")
    except Exception as exc:
        messages.error(request, f"Could not import resume: {exc}")
    return redirect("core:profile")


@require_POST
def save_common_answer(request: HttpRequest) -> HttpResponse:
    """Save one or more repeatable question -> answer rules into profile.common_answers_json['custom_rules']."""
    profile = CandidateProfile.get_active()
    next_url = request.POST.get("next") or reverse("core:profile")
    labels = request.POST.getlist("question_label")
    answers = request.POST.getlist("answer_value")

    if not profile:
        messages.error(request, "No active profile found.")
        return redirect(next_url)

    saved_pairs: list[tuple[str, str]] = []
    for raw_label, raw_answer in zip(labels, answers):
        pattern = str(raw_label or "").rstrip("* ").strip()
        answer = str(raw_answer or "").strip()
        if pattern and answer:
            saved_pairs.append((pattern[:120], answer[:400]))

    if not saved_pairs:
        messages.warning(request, "Enter at least one answer before saving.")
        return redirect(next_url)

    ca = dict(profile.common_answers_json) if isinstance(profile.common_answers_json, dict) else {}
    rules = dict(ca.get("custom_rules")) if isinstance(ca.get("custom_rules"), dict) else {}
    for pattern, answer in saved_pairs:
        rules[pattern] = answer
    ca["custom_rules"] = rules
    profile.common_answers_json = ca
    profile.save(update_fields=["common_answers_json"])

    if len(saved_pairs) == 1:
        p, a = saved_pairs[0]
        messages.success(request, f"Saved auto-fill rule: \"{p[:50]}\" -> \"{a[:40]}\".")
    else:
        messages.success(request, f"Saved {len(saved_pairs)} auto-fill rules for future applications.")
    return redirect(next_url)


def demo_apply_form(request: HttpRequest) -> HttpResponse:
    """Built-in safe ATS-style application sandbox for testing Playwright pre-fill without spamming real employers."""
    job_id = request.GET.get("job_id")
    job = Job.objects.filter(pk=job_id).first() if job_id and job_id.isdigit() else None
    submitted = request.method == "POST"
    return render(request, "core/demo_apply.html", {"job": job, "submitted": submitted})


@require_POST
def batch_action(request: HttpRequest) -> HttpResponse:
    """Handle multi-select actions from the Open Roles feed (prepare batch, save, dismiss)."""
    raw_ids = request.POST.getlist("job_ids")
    ids = [int(x) for x in raw_ids if str(x).isdigit()]
    action = request.POST.get("action", "prepare_batch").strip()
    next_url = request.POST.get("next") or reverse("core:jobs_list")

    if not ids:
        messages.warning(request, "Select at least one job first.")
        return redirect(next_url)

    jobs = list(Job.objects.filter(pk__in=ids))
    if not jobs:
        messages.warning(request, "No matching jobs found.")
        return redirect(next_url)

    if action == "save":
        Job.objects.filter(pk__in=ids).update(status="saved")
        messages.success(request, f"Saved {len(jobs)} selected role(s).")
        return redirect(next_url)

    if action == "dismiss":
        Job.objects.filter(pk__in=ids).update(status="dismissed")
        messages.success(request, f"Dismissed {len(jobs)} selected role(s).")
        return redirect(next_url)

    # prepare_batch: tailor any role missing an active packet, then open the batch workspace
    profile = CandidateProfile.get_active()
    tailored_now = 0
    for job in jobs:
        if not job.active_packet:
            generate_tailored_packet(job, profile)
            tailored_now += 1

    batch = BatchApplySession.objects.create(status="ready")
    batch.jobs.set(jobs)
    messages.success(
        request,
        f"Batch #{batch.pk} ready with {len(jobs)} role(s) ({tailored_now} newly tailored). "
        "Review packets below or launch multi-tab Playwright pre-fill.",
    )
    return redirect("core:batch_detail", batch_id=batch.pk)


def batches_list(request: HttpRequest) -> HttpResponse:
    batches = BatchApplySession.objects.prefetch_related("jobs").all()[:30]
    return render(
        request,
        "core/batches_list.html",
        {**_base_context(), "batches": batches, "nav_active": "jobs"},
    )


def batch_detail(request: HttpRequest, batch_id: int) -> HttpResponse:
    batch = get_object_or_404(BatchApplySession.objects.prefetch_related("jobs"), pk=batch_id)
    jobs = list(batch.jobs.order_by("-fit_score"))
    items = [
        {
            "job": job,
            "packet": job.active_packet,
            "attempt": job.attempts.first(),
        }
        for job in jobs
    ]
    ids_str = " ".join(str(j.pk) for j in jobs)
    return render(
        request,
        "core/batch_detail.html",
        {
            **_base_context(),
            "batch": batch,
            "jobs": jobs,
            "items": items,
            "cli_command": f"python manage.py apply_batch {ids_str} --headed",
            "nav_active": "jobs",
        },
    )


@require_POST
def batch_prefill_demo(request: HttpRequest, batch_id: int) -> HttpResponse:
    """Safely dry-run Playwright multi-tab pre-fill against the built-in Demo ATS form for all jobs in batch."""
    batch = get_object_or_404(BatchApplySession.objects.prefetch_related("jobs"), pk=batch_id)
    jobs = list(batch.jobs.order_by("-fit_score"))
    demo_url = request.build_absolute_uri(reverse("core:demo_apply"))
    attempts = run_batch_prefill_session(
        jobs,
        headed=False,
        demo_base_url=demo_url,
        interactive_wait=False,
    )
    ok_count = sum(1 for a in attempts if a.status in ("prefilled_paused", "blocked_captcha"))
    messages.success(
        request,
        f"Batch dry-run finished across {len(attempts)} tab(s): {ok_count} pre-filled & paused before Submit.",
    )
    return redirect("core:batch_detail", batch_id=batch.pk)


@require_POST
def batch_launch_browser_apply(request: HttpRequest, batch_id: int) -> HttpResponse:
    """Spawn a detached visible Playwright multi-tab pre-fill window for all roles in the batch."""
    batch = get_object_or_404(BatchApplySession.objects.prefetch_related("jobs"), pk=batch_id)
    for job in batch.jobs.all():
        if not job.active_packet:
            generate_tailored_packet(job)
    try:
        pid = launch_headed_prefill_subprocess(session_id=batch.pk)
        messages.success(
            request,
            f"Launching Chromium with {batch.jobs.count()} tab(s) (PID {pid}). Review each tab, submit manually, "
            "then click Mark All Applied & Log when finished.",
        )
    except Exception as exc:
        messages.error(request, f"Could not launch multi-tab browser: {exc}")
    return redirect("core:batch_detail", batch_id=batch.pk)


@require_POST
def batch_mark_applied(request: HttpRequest, batch_id: int) -> HttpResponse:
    """Mark every job in the batch as Applied in JobPilot's tracker."""
    batch = get_object_or_404(BatchApplySession.objects.prefetch_related("jobs"), pk=batch_id)
    jobs = list(batch.jobs.all())
    for job in jobs:
        job.status = "applied"
        if not job.applied_at:
            job.applied_at = timezone.now()
        job.save(update_fields=["status", "applied_at"])
    batch.status = "completed"
    batch.save(update_fields=["status"])
    messages.success(request, f"Marked {len(jobs)} role(s) as Applied.")
    return redirect("core:batch_detail", batch_id=batch.pk)
