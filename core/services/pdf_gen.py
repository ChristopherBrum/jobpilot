"""ATS-friendly single-column PDF generator using Playwright Chrome (with 1-page ReportLab fallback)."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone

from core.models import CandidateProfile, TailoredPacket

logger = logging.getLogger(__name__)


def _safe_slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", value).strip("_").lower()[:40] or "role"


def _clean_filename_part(value: str, *, max_len: int = 90) -> str:
    """Keep human-readable casing and spaces while stripping unsafe filesystem characters and punctuation."""
    text = str(value or "").strip()
    # Replace separators and punctuation with spaces (matches e.g. '11x Software Engineer Agents')
    text = re.sub(r'[<>:"/\\|?*,;()\[\]{}&—–]+', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-")
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0].strip(" .-")
    return text


def build_packet_filenames(profile: CandidateProfile, job: Any) -> tuple[str, str]:
    """Return (resume_filename, cover_letter_filename) using '<Full Name> Resume - <Company> <Title>.pdf'."""
    name = _clean_filename_part(profile.full_name, max_len=60) or "Candidate"
    role_part = _clean_filename_part(f"{job.company} {job.title}", max_len=110) or "Role"
    return (
        f"{name} Resume - {role_part}.pdf",
        f"{name} Cover Letter - {role_part}.pdf",
    )


def _strip_url_scheme(url: str) -> str:
    cleaned = re.sub(r"^https?://(?:www\.)?", "", str(url or "").strip(), flags=re.IGNORECASE)
    return cleaned.rstrip("/")


def _normalize_href(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if re.match(r"^https?://", raw, flags=re.IGNORECASE):
        return raw
    return f"https://{raw.lstrip('/')}"


def format_contact_entries(profile: CandidateProfile) -> list[dict[str, str]]:
    """Return single-line contact entries with clickable hrefs for LinkedIn and GitHub."""
    entries: list[dict[str, str]] = []
    if str(profile.email or "").strip():
        entries.append({"label": str(profile.email).strip(), "href": ""})
    if str(profile.phone or "").strip():
        entries.append({"label": str(profile.phone).strip(), "href": ""})
    if str(profile.linkedin_url or "").strip():
        entries.append({
            "label": _strip_url_scheme(profile.linkedin_url),
            "href": _normalize_href(profile.linkedin_url),
        })
    if str(profile.github_url or "").strip():
        entries.append({
            "label": _strip_url_scheme(profile.github_url),
            "href": _normalize_href(profile.github_url),
        })
    if str(profile.portfolio_url or "").strip():
        entries.append({
            "label": _strip_url_scheme(profile.portfolio_url),
            "href": _normalize_href(profile.portfolio_url),
        })
    if str(profile.location or "").strip():
        entries.append({"label": str(profile.location).strip(), "href": ""})
    return entries


def format_contact_items(profile: CandidateProfile) -> list[str]:
    """Return compact single-line contact values in display order."""
    return [entry["label"] for entry in format_contact_entries(profile)]


def _format_contact_html_reportlab(profile: CandidateProfile, text_color: str = "#4F5962") -> str:
    parts: list[str] = []
    for entry in format_contact_entries(profile):
        label = _esc(entry["label"])
        if entry["href"]:
            href = xml_escape(entry["href"], {'"': "&quot;"})
            parts.append(f'<link href="{href}" color="{text_color}">{label}</link>')
        else:
            parts.append(label)
    return "  <font color='#B4BCC4'>•</font>  ".join(parts)


def clean_header_title(raw_title: str) -> str:
    """Guarantee header title never includes technologies or delimiter lists."""
    text = str(raw_title or "").strip()
    text = re.split(r"\s*[·|•—–]\s*|\s+-\s+(?=[A-Z0-9])", text, maxsplit=1)[0].strip()
    text = re.sub(r"\s*\([^)]*\)\s*$", "", text).strip()
    text = re.split(r"\s*,\s*", text, maxsplit=1)[0].strip()
    return text or "Software Engineer"


def _parse_cert_items(profile: CandidateProfile) -> list[dict[str, str]]:
    """Split certifications like 'AWS Certified Cloud Practitioner (2024)' into {name, year}."""
    items: list[dict[str, str]] = []
    for raw in profile.certifications_json or []:
        if isinstance(raw, dict):
            name = str(raw.get("name", "")).strip()
            year = str(raw.get("year", "")).strip()
            if name:
                items.append({"name": name, "year": year})
            continue
        text = str(raw or "").strip()
        if not text:
            continue
        match = re.match(r"^(.*?)\s*\((\d{4}(?:\s*[–-]\s*(?:\d{4}|Present))?)\)\s*$", text)
        if match:
            items.append({"name": match.group(1).strip(), "year": match.group(2).strip()})
        else:
            items.append({"name": text, "year": ""})
    return items


def count_pdf_pages(path: Path) -> int:
    """Return the number of pages in a PDF file without external dependencies."""
    try:
        data = path.read_bytes()
        # Match "/Type /Page" (excluding "/Type /Pages")
        return max(0, len(re.findall(rb"/Type\s*/Page\b(?!\s*s)", data)))
    except Exception:
        return 0


def _resolve_chrome_executable() -> str | None:
    configured = getattr(settings, "CHROME_EXECUTABLE_PATH", "")
    if configured and Path(configured).exists():
        return configured
    for candidate in (
        # Linux
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        # macOS
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def _render_html_to_pdf_playwright(html_content: str, out_path: Path, *, single_page: bool = False) -> bool:
    """Render HTML string to a clean selectable-text PDF via Playwright.

    When single_page=True, measures actual rendered print height AND verifies the
    real generated PDF page count, stepping `scale` down gently (never clipping or
    truncating with page_ranges) until all content fits cleanly onto exactly 1 US Letter page.
    """
    try:
        from playwright.sync_api import sync_playwright

        executable = _resolve_chrome_executable()
        launch_kwargs: dict[str, Any] = {
            "headless": True,
            "args": ["--no-sandbox", "--disable-dev-shm-usage"],
        }
        if executable:
            launch_kwargs["executable_path"] = executable

        if single_page:
            margins = {"top": "0.44in", "bottom": "0.44in", "left": "0.50in", "right": "0.50in"}
            vp_width, vp_height, max_height = 720, 972, 960.0
        else:
            margins = {"top": "0.85in", "bottom": "0.85in", "left": "0.95in", "right": "0.95in"}
            vp_width, vp_height, max_height = 634, 893, 893.0

        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={"width": vp_width, "height": vp_height})
            page.emulate_media(media="print")
            page.set_content(html_content, wait_until="load")

            if not single_page:
                page.pdf(
                    path=str(out_path),
                    format="Letter",
                    prefer_css_page_size=True,
                    print_background=True,
                    margin=margins,
                )
            else:
                # Start from measured content ratio, then confirm actual PDF page count == 1
                body_height = float(page.evaluate("() => document.body.getBoundingClientRect().height") or 0)
                start_scale = 1.0
                if body_height > max_height:
                    start_scale = max(0.64, round(max_height / body_height, 2))

                candidate_scales = [
                    s for s in [start_scale, 0.98, 0.96, 0.94, 0.92, 0.90, 0.87, 0.84, 0.80, 0.76, 0.72, 0.68, 0.64]
                    if s <= start_scale + 0.001
                ]
                seen: set[float] = set()
                ordered_scales: list[float] = []
                for s in candidate_scales:
                    if s not in seen:
                        seen.add(s)
                        ordered_scales.append(s)

                for scale in ordered_scales:
                    page.pdf(
                        path=str(out_path),
                        format="Letter",
                        prefer_css_page_size=True,
                        print_background=True,
                        scale=scale,
                        margin=margins,
                    )
                    if count_pdf_pages(out_path) == 1:
                        break

            browser.close()
        return out_path.exists() and out_path.stat().st_size > 0
    except Exception as exc:
        logger.warning("Playwright PDF rendering failed, falling back to ReportLab: %s", exc)
        return False


def _esc(val: Any) -> str:
    return xml_escape(str(val or ""))


def _build_resume_reportlab_once(
    packet: TailoredPacket,
    profile: CandidateProfile,
    out_path: Path,
    scale: float,
) -> int:
    """Build a polished ReportLab resume PDF at a given scale and return page count."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    accent = colors.HexColor("#1C5D49")
    rule_gray = colors.HexColor("#D3D0C8")
    ink_dark = colors.HexColor("#111518")
    ink_body = colors.HexColor("#22282E")
    ink_muted = colors.HexColor("#4F5962")
    ink_italic = colors.HexColor("#55606A")

    margin_x = max(0.38, 0.52 * scale) * inch
    margin_y = max(0.32, 0.45 * scale) * inch
    content_width = letter[0] - (2 * margin_x)

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=letter,
        leftMargin=margin_x,
        rightMargin=margin_x,
        topMargin=margin_y,
        bottomMargin=margin_y,
    )
    styles = getSampleStyleSheet()
    name_style = ParagraphStyle(
        "Name",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=max(14.0, 20.0 * scale),
        leading=max(16.0, 22.0 * scale),
        spaceAfter=1.5 * scale,
        textColor=ink_dark,
    )
    headline_style = ParagraphStyle(
        "Headline",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=max(8.0, 9.8 * scale),
        leading=max(9.8, 12.0 * scale),
        spaceAfter=2.5 * scale,
        textColor=accent,
    )
    contact_style = ParagraphStyle(
        "Contact",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=max(6.8, 7.8 * scale),
        leading=max(8.5, 10.0 * scale),
        textColor=ink_muted,
    )
    sec_style = ParagraphStyle(
        "Sec",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=max(6.8, 7.8 * scale),
        leading=max(8.4, 9.8 * scale),
        spaceBefore=max(5.0, 9.0 * scale),
        spaceAfter=1.5 * scale,
        textColor=accent,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "Body",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=max(7.1, 8.4 * scale),
        leading=max(9.0, 11.4 * scale),
        spaceAfter=max(0.8, 1.5 * scale),
        textColor=ink_body,
    )
    role_title_style = ParagraphStyle(
        "RoleTitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=max(7.4, 8.9 * scale),
        leading=max(9.2, 11.2 * scale),
        textColor=ink_dark,
    )
    role_meta_style = ParagraphStyle(
        "RoleMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=max(6.8, 7.9 * scale),
        leading=max(8.8, 10.6 * scale),
        alignment=TA_RIGHT,
        textColor=ink_muted,
    )
    role_subtitle_style = ParagraphStyle(
        "RoleSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica-Oblique",
        fontSize=max(6.8, 7.85 * scale),
        leading=max(8.6, 10.4 * scale),
        spaceAfter=max(1.2, 2.5 * scale),
        textColor=ink_italic,
    )
    bullet_style = ParagraphStyle(
        "Bullet",
        parent=body_style,
        fontSize=max(7.0, 8.25 * scale),
        leading=max(8.9, 11.1 * scale),
        leftIndent=11,
        firstLineIndent=-7,
        spaceAfter=max(1.0, 2.0 * scale),
    )
    skill_cat_style = ParagraphStyle(
        "SkillCat",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=max(6.6, 7.5 * scale),
        leading=max(8.4, 10.6 * scale),
        textColor=accent,
    )
    skill_val_style = ParagraphStyle(
        "SkillVal",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=max(6.9, 8.1 * scale),
        leading=max(8.6, 10.9 * scale),
        textColor=ink_body,
    )

    def add_section_header(title: str) -> None:
        story.append(Paragraph(title, sec_style))
        story.append(HRFlowable(width="100%", thickness=0.75, color=rule_gray, spaceBefore=0, spaceAfter=max(2.5, 4.5 * scale)))

    def make_split_row(left_html: str, right_html: str, left_style: ParagraphStyle, right_style: ParagraphStyle, top_pad: float = 0) -> Table:
        right_w = max(92, 128 * scale)
        tbl = Table(
            [[Paragraph(left_html, left_style), Paragraph(right_html, right_style)]],
            colWidths=[content_width - right_w, right_w],
        )
        tbl.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), top_pad),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0.5 * scale),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return tbl

    header_title = clean_header_title(packet.tailored_headline or profile.headline)
    contact_line = _format_contact_html_reportlab(profile, "#4F5962")
    story: list[Any] = [
        Paragraph(_esc(profile.full_name), name_style),
        Paragraph(_esc(header_title), headline_style),
        Paragraph(contact_line, contact_style),
        Spacer(1, max(3, 6 * scale)),
        HRFlowable(width="100%", thickness=1.2, color=accent, spaceBefore=0, spaceAfter=max(2, 4 * scale)),
    ]

    if packet.tailored_summary:
        add_section_header("SUMMARY")
        story.append(Paragraph(_esc(packet.tailored_summary), body_style))

    if isinstance(packet.tailored_experience_json, list) and packet.tailored_experience_json:
        add_section_header("EXPERIENCE")
        for idx, role in enumerate(packet.tailored_experience_json):
            company = _esc(role.get("company", ""))
            left = f"<b>{_esc(role.get('title', ''))}</b>" + (f", <b><font color='#2D353C'>{company}</font></b>" if company else "")
            meta = " · ".join(filter(None, [role.get("location", ""), role.get("dates", "")]))
            story.append(make_split_row(left, _esc(meta), role_title_style, role_meta_style, top_pad=0 if idx == 0 else max(3.5, 6.5 * scale)))
            if role.get("subtitle"):
                story.append(Paragraph(_esc(role["subtitle"]), role_subtitle_style))
            for b in role.get("bullets") or []:
                story.append(Paragraph(f"• {_esc(b)}", bullet_style))

    if isinstance(packet.tailored_projects_json, list) and packet.tailored_projects_json:
        add_section_header("PROJECTS")
        for idx, proj in enumerate(packet.tailored_projects_json):
            if idx > 0:
                story.append(Spacer(1, max(1.5, 3.0 * scale)))
            tech = f"  <i><font color='#5A636C'>({_esc(proj.get('tech', ''))})</font></i>" if proj.get("tech") else ""
            story.append(Paragraph(f"<b>{_esc(proj.get('name', ''))}</b>{tech}", role_title_style))
            if proj.get("description"):
                story.append(Paragraph(_esc(proj.get("description", "")), body_style))

    if (profile.ai_workflow or "").strip():
        add_section_header("AI-AUGMENTED WORKFLOW")
        story.append(Paragraph(f"• {_esc(profile.ai_workflow.strip())}", bullet_style))

    if isinstance(profile.education_json, list) and profile.education_json:
        add_section_header("EDUCATION")
        for edu in profile.education_json:
            left = f"<b>{_esc(edu.get('school', ''))}</b>, {_esc(edu.get('degree', ''))}"
            story.append(make_split_row(left, _esc(edu.get("dates", "")), body_style, role_meta_style))

    cert_items = _parse_cert_items(profile)
    if cert_items:
        add_section_header("CERTIFICATIONS")
        for cert in cert_items:
            story.append(make_split_row(f"<b>{_esc(cert['name'])}</b>", _esc(cert["year"]), body_style, role_meta_style))

    if isinstance(packet.tailored_skills_json, dict) and packet.tailored_skills_json:
        add_section_header("SKILLS")
        label_w = max(92, 114 * scale)
        rows = []
        for cat, items in packet.tailored_skills_json.items():
            if items:
                joined = ", ".join(_esc(i) for i in items)
                rows.append([Paragraph(_esc(cat).upper(), skill_cat_style), Paragraph(joined, skill_val_style)])
        if rows:
            skills_tbl = Table(rows, colWidths=[label_w, content_width - label_w])
            skills_tbl.setStyle(TableStyle([
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), max(0.8, 1.5 * scale)),
                ("BOTTOMPADDING", (0, 0), (-1, -1), max(0.8, 1.5 * scale)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            story.append(skills_tbl)

    doc.build(story)
    return count_pdf_pages(out_path)


def _render_resume_reportlab(packet: TailoredPacket, profile: CandidateProfile, out_path: Path) -> None:
    """Pure-Python ATS-friendly fallback PDF generator that enforces 1-page output."""
    for scale in (1.0, 0.96, 0.92, 0.88, 0.84, 0.80, 0.75, 0.70, 0.65):
        pages = _build_resume_reportlab_once(packet, profile, out_path, scale=scale)
        if pages == 1:
            return


def _render_cover_letter_reportlab(packet: TailoredPacket, profile: CandidateProfile, out_path: Path) -> None:
    """Pure-Python minimalist cover letter fallback PDF generator using ReportLab."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=letter,
        leftMargin=0.95 * inch,
        rightMargin=0.95 * inch,
        topMargin=0.85 * inch,
        bottomMargin=0.85 * inch,
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "CLBody", parent=styles["Normal"], fontName="Helvetica",
        fontSize=10.5, leading=16.8, spaceAfter=12, textColor=colors.HexColor("#1F2429"),
    )

    story: list[Any] = []
    for para in packet.cover_letter_text.split("\n\n"):
        clean = _esc(para.strip()).replace("\n", "<br/>")
        if clean:
            story.append(Paragraph(clean, body_style))
    doc.build(story)


def render_packet_pdfs(packet: TailoredPacket, profile: CandidateProfile) -> tuple[Path, Path]:
    """Generate both resume (strictly 1-page) and cover letter ATS-friendly PDFs."""
    folder = Path(settings.GENERATED_DIR) / f"job_{packet.job_id}_v{packet.version}"
    folder.mkdir(parents=True, exist_ok=True)
    resume_filename, cover_filename = build_packet_filenames(profile, packet.job)
    resume_path = folder / resume_filename
    cover_path = folder / cover_filename

    ctx = {
        "packet": packet,
        "profile": profile,
        "job": packet.job,
        "header_title": clean_header_title(packet.tailored_headline or profile.headline),
        "contact_items": format_contact_items(profile),
        "contact_entries": format_contact_entries(profile),
        "cert_items": _parse_cert_items(profile),
        "today_display": timezone.now().strftime("%B %d, %Y"),
        "cover_paragraphs": [p.strip() for p in packet.cover_letter_text.split("\n\n") if p.strip()],
    }

    resume_html = render_to_string("core/resume_pdf.html", ctx)
    cover_html = render_to_string("core/cover_letter_pdf.html", ctx)

    if not _render_html_to_pdf_playwright(resume_html, resume_path, single_page=True):
        _render_resume_reportlab(packet, profile, resume_path)

    if not _render_html_to_pdf_playwright(cover_html, cover_path, single_page=False):
        _render_cover_letter_reportlab(packet, profile, cover_path)

    return resume_path, cover_path
