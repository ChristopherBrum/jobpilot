"""Human-in-the-loop Playwright application pre-filler.

Safety guarantees:
- NEVER clicks Submit buttons.
- NEVER attempts to bypass CAPTCHAs, bot gates, or authentication walls.
- Always pauses for human review and logs filled vs. still-empty fields.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.utils import timezone

from core.models import ApplicationAttempt, CandidateProfile, Job, TailoredPacket
from core.services.pdf_gen import _resolve_chrome_executable

logger = logging.getLogger(__name__)


def _split_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in (full_name or "").strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


_DEFAULT_SECONDARY_TITLE_RE = re.compile(
    r"\b(platform|infrastructure|infra|systems|distributed|real[- ]?time|websocket|streaming|networking|messaging|backend|node(?:\.js)?)\b",
    re.IGNORECASE,
)
_DEFAULT_SECONDARY_DESC_RE = re.compile(
    r"\b(websockets?|socket\.io|real[- ]?time|distributed systems?|low[- ]latency|high[- ]concurrency|concurrent (?:users|connections)|"
    r"auto[- ]?scaling|horizontal scaling|event[- ]driven|streaming|connection state|pub/?sub)\b",
    re.IGNORECASE,
)


def _pick_other_link_url(job: Any, profile: CandidateProfile) -> str:
    """Pick the most relevant 'Other' / Portfolio link configured on the CandidateProfile.

    Uses `profile.secondary_portfolio_url` when configured and matching either
    `profile.secondary_portfolio_keywords` or default systems/real-time keywords;
    otherwise returns `profile.portfolio_url` (or empty string if unset).
    """
    primary = (getattr(profile, "portfolio_url", "") or "").strip()
    secondary = (getattr(profile, "secondary_portfolio_url", "") or "").strip()
    if secondary:
        title = str(getattr(job, "title", "") or "")
        desc = str(getattr(job, "description_text", "") or "")[:3000]
        raw_kws = str(getattr(profile, "secondary_portfolio_keywords", "") or "").strip()
        if raw_kws:
            kws = [k.strip() for k in raw_kws.split(",") if k.strip()]
            pat = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in kws) + r")\b", re.IGNORECASE)
            title_hit = bool(pat.search(title))
            desc_hits = len({m.group(0).lower() for m in pat.finditer(desc)})
        else:
            title_hit = bool(_DEFAULT_SECONDARY_TITLE_RE.search(title))
            desc_hits = len({m.group(0).lower() for m in _DEFAULT_SECONDARY_DESC_RE.finditer(desc)})
        if (title_hit and desc_hits >= 1) or desc_hits >= 2:
            return secondary
    return primary


def _detect_captcha_or_login(page: Any) -> str | None:
    """Detect common anti-bot challenges or login walls without interacting with them."""
    try:
        html_low = (page.content() or "").lower()
        if any(k in html_low for k in ("hcaptcha.com", "recaptcha/api", "challenges.cloudflare.com", "cf-turnstile")):
            for sel in ('iframe[src*="recaptcha"]', 'iframe[src*="hcaptcha"]', 'iframe[src*="turnstile"]'):
                loc = page.locator(sel)
                if loc.count() > 0:
                    return "CAPTCHA widget detected — complete verification manually in the browser window."
        if re.search(r"\b(sign in to apply|log in to continue|create an account to apply)\b", html_low):
            return "Sign-in / account wall detected — log in manually before submitting."
    except Exception:
        pass
    return None


def _is_field_empty(loc: Any) -> bool:
    try:
        tag = (loc.evaluate("el => el.tagName.toLowerCase()") or "")
        if tag in ("input", "textarea"):
            itype = (loc.get_attribute("type") or "text").lower()
            if itype in ("checkbox", "radio"):
                return not loc.is_checked()
            val = (loc.input_value() or "").strip()
            return val == ""
        if tag == "select":
            val = (loc.input_value() or "").strip()
            return val == ""
    except Exception:
        return False
    return True


def _pick_best_option_index(options: list[str], candidates: list[str]) -> int | None:
    """Pick best matching option index (exact -> starts-with -> word boundary -> substring).

    Avoids matching 'United States Minor Outlying Islands' when looking for 'United States'.
    """
    cleaned_opts = [re.sub(r"\s+", " ", o or "").strip() for o in options]
    opts_low = [o.lower() for o in cleaned_opts]

    for cand in candidates:
        c = re.sub(r"\s+", " ", str(cand or "")).strip().lower()
        if not c:
            continue
        # 1. Exact match
        for idx, o in enumerate(opts_low):
            if o == c:
                return idx
        # 2. Country phone code like "United States +1" or "United States (USA)"
        if c in ("united states", "us", "usa"):
            for idx, o in enumerate(opts_low):
                if re.match(r"^united states(?:\s+of\s+america)?(?:\s*\+\d+|\s*\([^)]*\))?$", o):
                    return idx
        # 3. Starts with candidate followed by punctuation/space/end (not longer country name)
        pat_start = re.compile(rf"^{re.escape(c)}(?:$|\s*[+\-\(\[,:])", re.I)
        for idx, o in enumerate(cleaned_opts):
            if pat_start.match(o):
                return idx
        # 4. Word-boundary match
        pat_word = re.compile(rf"\b{re.escape(c)}\b", re.I)
        for idx, o in enumerate(cleaned_opts):
            if pat_word.search(o) and "minor outlying" not in o.lower():
                return idx
    return None


def _expand_choice_candidates(raw_value: str) -> list[str]:
    """Expand comma- or ' or '-separated option preferences into ordered match candidates."""
    text = str(raw_value or "").strip()
    if not text:
        return []
    out: list[str] = [text]
    for part in re.split(r"\s*,\s*|\s+or\s+", text, flags=re.IGNORECASE):
        p = part.strip().strip('"').strip("'")
        if p and p.lower() not in {x.lower() for x in out}:
            out.append(p)
    return out


def _try_fill_selectors(
    page: Any,
    selectors: list[str],
    value: str,
    label: str,
    filled: list[dict[str, str]],
    *,
    only_if_empty: bool = False,
) -> bool:
    if not value:
        return False
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=400):
                if only_if_empty and not _is_field_empty(loc):
                    return True
                loc.fill(value)
                filled.append({"field": label, "selector": sel, "value_preview": value[:80]})
                return True
        except Exception:
            continue
    return False


def _try_select_native(loc: Any, candidates: list[str], label: str, filled: list[dict[str, str]]) -> bool:
    try:
        opt_data = loc.evaluate(
            """el => Array.from(el.options).map(o => ({text: (o.textContent || '').trim(), value: o.value}))"""
        )
        if not isinstance(opt_data, list) or not opt_data:
            return False
        texts = [d["text"] for d in opt_data]
        idx = _pick_best_option_index(texts, candidates)
        if idx is None:
            return False
        chosen = opt_data[idx]
        if chosen.get("value") is not None:
            loc.select_option(value=chosen["value"])
        else:
            loc.select_option(label=chosen["text"])
        filled.append({"field": label, "selector": "select", "value_preview": chosen["text"][:80]})
        return True
    except Exception:
        return False


def _host_page(root: Any) -> Any:
    """Return the owning Playwright Page for a Page or child Frame."""
    return root if hasattr(root, "keyboard") else root.page


_IGNORED_FRAME_HINTS = (
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "challenges.cloudflare.com",
    "doubleclick",
    "googletagmanager",
    "analytics",
    "youtube",
    "vimeo",
)
_ATS_FRAME_HINTS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "workable.com",
    "icims.com",
    "bamboohr.com",
    "rippling.com",
    "job-boards.",
)

_HAS_APPLICATION_FORM_JS = """(isChildFrame) => {
    const isVisible = (el) => {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return false;
        const st = window.getComputedStyle(el);
        return st.visibility !== 'hidden' && st.display !== 'none';
    };
    const strongSelectors = [
        '#first_name',
        'input[name="first_name"]',
        'input[name="firstName"]',
        'input[name="last_name"]',
        'input[name="lastName"]',
        'input[name="_systemfield_name"]',
        'input[name="_systemfield_email"]',
        'input[name*="linkedin" i]',
        'input[type="file"][name*="resume" i]',
        'input[type="file"][id*="resume" i]',
    ];
    for (const sel of strongSelectors) {
        for (const el of document.querySelectorAll(sel)) {
            if (isVisible(el)) return true;
        }
    }
    if (isChildFrame) {
        for (const el of document.querySelectorAll('input[type="email"], input[name="email"], input[name="name"]')) {
            if (isVisible(el)) return true;
        }
    }
    // Generic multi-field form fallback (ignores single newsletter/search/login inputs)
    for (const form of document.querySelectorAll('form')) {
        if (!isVisible(form)) continue;
        const formText = (form.getAttribute('action') || '') + ' ' + (form.className || '') + ' ' + (form.id || '');
        if (/newsletter|subscribe|search|login|signin|sign-in/i.test(formText)) continue;
        const fields = Array.from(form.querySelectorAll('input, textarea, select')).filter(el => {
            if (!isVisible(el)) return false;
            const t = (el.type || 'text').toLowerCase();
            return !['hidden', 'submit', 'button', 'reset', 'image', 'checkbox', 'radio'].includes(t);
        });
        const hasEmailOrName = fields.some(el => {
            const t = (el.type || '').toLowerCase();
            const n = (el.name || el.id || '').toLowerCase();
            return t === 'email' || n.includes('email') || n.includes('name');
        });
        if (fields.length >= 2 && hasEmailOrName) return true;
    }
    return false;
}"""


def _scope_has_application_form(scope: Any, *, is_child_frame: bool = False) -> bool:
    try:
        return bool(scope.evaluate(_HAS_APPLICATION_FORM_JS, is_child_frame))
    except Exception:
        return False


def _find_form_root(page: Any) -> Any | None:
    """Return the Page or embedded ATS child Frame containing a visible application form."""
    if _scope_has_application_form(page, is_child_frame=False):
        return page

    main_frame = getattr(page, "main_frame", None)
    frames = list(getattr(page, "frames", []) or [])
    # Check likely ATS embed frames first, then other non-captcha child frames
    candidate_frames = []
    for frame in frames:
        if frame is main_frame:
            continue
        f_url = (getattr(frame, "url", "") or "").lower()
        if any(h in f_url for h in _IGNORED_FRAME_HINTS):
            continue
        priority = 0 if any(h in f_url for h in _ATS_FRAME_HINTS) else 1
        candidate_frames.append((priority, frame))

    for _, frame in sorted(candidate_frames, key=lambda item: item[0]):
        if _scope_has_application_form(frame, is_child_frame=True):
            return frame
    return None


def _find_apply_cta_locator(page: Any) -> Any | None:
    """Find a visible 'Apply' / 'Apply now' CTA button or link without matching 'Applied' or 'Apply filter'.

    Stamps `data-jobpilot-apply-cta="1"` directly onto the matched element inside JS so
    React/Next.js DOM mutations between evaluate() and click() can never shift a numeric index
    onto an unrelated link (e.g. "Back to open positions").
    """
    try:
        found = page.evaluate(
            """() => {
                document.querySelectorAll('[data-jobpilot-apply-cta]').forEach(n => n.removeAttribute('data-jobpilot-apply-cta'));
                const strictRe = /^\\s*apply(?:\\s+now|\\s+for\\s+this\\s+(?:job|role|position|opening)|\\s+for\\s+(?:the\\s+)?(?:job|role|position)|\\s+here|\\s+online|\\s+today)?\\s*$/i;
                const badRe = /\\b(applied|filter|filters|changes|coupon|promo|code|discount|how to apply|back to|all positions|open positions|view all|see all)\\b/i;
                const indexPathRe = /\\/(?:positions|careers|jobs|search)\\/?$/i;
                const isVisible = (el) => {
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) return false;
                    const st = window.getComputedStyle(el);
                    return st.visibility !== 'hidden' && st.display !== 'none' && !el.disabled;
                };
                const els = Array.from(document.querySelectorAll('a, button, [role="button"]'));
                let fallbackEl = null;
                for (let i = 0; i < els.length; i++) {
                    const el = els[i];
                    if (!isVisible(el)) continue;
                    const text = (el.innerText || el.textContent || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                    if (!text || badRe.test(text)) continue;
                    const rawHref = (el.getAttribute('href') || '').trim();
                    if (el.tagName.toLowerCase() === 'a' && rawHref && !rawHref.includes('#app') && !rawHref.includes('gh_jid=')) {
                        const rawPath = rawHref.split('?')[0].split('#')[0];
                        const hasQueryOrHash = rawHref.includes('?') || rawHref.includes('#');
                        if (!hasQueryOrHash && indexPathRe.test(rawPath)) continue;
                        try {
                            const u = new URL(rawHref, window.location.href);
                            if (indexPathRe.test(u.pathname) && !u.search && !u.hash) continue;
                        } catch (_) {}
                    }
                    if (strictRe.test(text)) {
                        el.setAttribute('data-jobpilot-apply-cta', '1');
                        return true;
                    }
                    if (!fallbackEl && el.tagName.toLowerCase() === 'a') {
                        const href = rawHref.toLowerCase();
                        if (
                            (href.includes('#app') || href.includes('greenhouse.io/') || href.includes('ashbyhq.com/') || href.includes('lever.co/'))
                            && /apply/i.test(text)
                        ) {
                            fallbackEl = el;
                        }
                    }
                }
                if (fallbackEl) {
                    fallbackEl.setAttribute('data-jobpilot-apply-cta', '1');
                    return true;
                }
                return false;
            }"""
        )
        if found:
            return page.locator('[data-jobpilot-apply-cta="1"]').first
    except Exception:
        pass
    return None


def _click_apply_cta(page: Any) -> bool:
    cta = _find_apply_cta_locator(page)
    if cta is None:
        return False
    try:
        cta.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        cta.click(timeout=4000)
        return True
    except Exception:
        try:
            cta.click(force=True, timeout=3000)
            return True
        except Exception:
            return False


def _resolve_direct_apply_url(job: Job, url: str) -> str:
    """Route custom-domain Greenhouse postings (e.g. coinbase.com/...?gh_jid=...) directly to Greenhouse's official form.

    Keeps `job.url` untouched for application tracking and user reference while avoiding
    marketing SPA wrappers that require extra clicks or misroute automated clicks.
    """
    raw = (url or "").strip()
    if not raw or raw == "about:blank":
        return raw
    try:
        parsed = urlparse(raw)
        host = (parsed.netloc or "").lower()
        if not host or host in ("localhost", "127.0.0.1") or host.startswith(("localhost:", "127.0.0.1:")):
            return raw
        if "greenhouse.io" in host:
            return raw
        qs = parse_qs(parsed.query)
        gh_jid = (qs.get("gh_jid") or [""])[0].strip()
        if not gh_jid and job.ats_type == "greenhouse" and str(job.external_id or "").isdigit():
            gh_jid = str(job.external_id).strip()
        if not gh_jid:
            return raw
        source = getattr(job, "source", None)
        if source is None or source.source_type != "greenhouse":
            return raw
        board_slug = (source.identifier or "").strip()
        if not board_slug:
            return raw
        return f"https://job-boards.greenhouse.io/embed/job_app?for={board_slug}&token={gh_jid}"
    except Exception:
        return raw


def _open_application_form(page: Any) -> tuple[Any, Any, bool]:
    """Wait for SPA hydration, click 'Apply now' if needed, and follow new tabs or embedded iframes.

    Returns (host_page, form_root, form_found).
    """
    # Phase 1: wait briefly for SPA hydration so either the form or Apply CTA renders
    for _ in range(16):
        root = _find_form_root(page)
        if root is not None:
            return page, root, True
        if _find_apply_cta_locator(page) is not None:
            break
        try:
            page.wait_for_timeout(250)
        except Exception:
            break

    # Double-check form didn't just mount right alongside the CTA check
    root = _find_form_root(page)
    if root is not None:
        return page, root, True

    # Phase 2: click Apply CTA and watch for inline form, SPA route change, iframe, or new tab
    context = getattr(page, "context", None)
    prev_pages = list(context.pages) if context is not None else [page]
    prev_ids = {id(p) for p in prev_pages}
    clicked = _click_apply_cta(page)
    host_page = page

    if not clicked:
        return host_page, host_page, False

    for _ in range(28):
        if context is not None:
            try:
                for cand in context.pages:
                    if id(cand) not in prev_ids and not cand.is_closed():
                        host_page = cand
                        prev_ids.add(id(cand))
                        try:
                            host_page.wait_for_load_state("domcontentloaded", timeout=10000)
                        except Exception:
                            pass
                        break
            except Exception:
                pass

        root = _find_form_root(host_page)
        if root is not None:
            try:
                host_page.wait_for_timeout(400)
            except Exception:
                pass
            return host_page, root, True

        try:
            host_page.wait_for_timeout(300)
        except Exception:
            break

    return host_page, host_page, False



def _try_select_combobox(
    page: Any,
    combo_loc: Any,
    candidates: list[str],
    label: str,
    filled: list[dict[str, str]],
    *,
    skip_if_has_value: bool = True,
    async_wait_ms: int = 0,
    type_query: str = "",
) -> bool:
    """Select an option from a Greenhouse v2 / React-Select / ARIA combobox (works on Page or Frame).

    Scopes option discovery strictly to the opened combobox's own listbox (`aria-controls` /
    `aria-owns`, or its nearest React-Select container) so hidden global option lists such as
    `intl-tel-input` phone country codes never hijack unrelated dropdowns.
    """
    hp = _host_page(page)
    try:
        try:
            combo_loc.scroll_into_view_if_needed(timeout=1500)
        except Exception:
            pass

        # Skip if React-Select already has a chosen single-value pill
        if skip_if_has_value:
            has_val = combo_loc.evaluate(
                """el => {
                    const container = el.closest('.select__control, .select__value-container, [class*="select__control"], [class*="combobox"]') || el.parentElement;
                    if (!container) return false;
                    const singleVal = container.querySelector('.select__single-value, [class*="single-value"], [class*="singleValue"]');
                    return !!(singleVal && (singleVal.textContent || '').trim());
                }"""
            )
            if has_val:
                return True

        # Click control (falling back to parent container if input itself is tiny/overlaid)
        try:
            combo_loc.click(timeout=1500)
        except Exception:
            parent_ctrl = combo_loc.locator("xpath=ancestor::div[contains(@class,'select__control') or contains(@class,'control')][1]")
            if parent_ctrl.count() > 0:
                parent_ctrl.first.click(timeout=1500)
            else:
                return False

        hp.wait_for_timeout(180)

        def _read_scoped_options() -> tuple[list[str], list[int]]:
            """Read visible non-placeholder options from THIS combobox's own listbox menu."""
            data = combo_loc.evaluate(
                """el => {
                    document.querySelectorAll('[data-jobpilot-opt-idx]').forEach(n => n.removeAttribute('data-jobpilot-opt-idx'));
                    const ac = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
                    let menu = ac ? document.getElementById(ac) : null;
                    if (!menu) {
                        const container = el.closest('.select__container, .select-shell, .select, [class*="select__container"], [class*="combobox"], .field, [class*="field"]');
                        if (container) {
                            menu = Array.from(container.querySelectorAll('.select__menu-list, .select__menu, [role="listbox"], .menu'))
                                .find(m => !m.closest('.iti, .iti__country-list, [id^="iti-"]')) || null;
                        }
                    }
                    // Fallback: any visible React-Select / listbox portal (strictly excluding intl-tel-input!)
                    if (!menu) {
                        const menus = Array.from(document.querySelectorAll('.select__menu-list, .select__menu, [role="listbox"]'));
                        menu = menus.find(m => {
                            if (m.matches('.iti__country-list, [id^="iti-"]') || m.closest('.iti, .iti__country-list')) return false;
                            const r = m.getBoundingClientRect();
                            return r.width > 0 && r.height > 0;
                        }) || null;
                    }
                    if (!menu) return [[], []];
                    const els = Array.from(menu.querySelectorAll('[role="option"], .select__option, div[id*="react-select"][id*="-option-"]'));
                    const texts = [];
                    const idxs = [];
                    for (let i = 0; i < Math.min(els.length, 300); i++) {
                        const opt = els[i];
                        const r = opt.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) continue;
                        const t = (opt.textContent || '').replace(/\\s+/g, ' ').trim();
                        if (!t) continue;
                        const low = t.toLowerCase();
                        if (low === 'loading...' || low === 'no options' || low.startsWith('type to search')) continue;
                        opt.setAttribute('data-jobpilot-opt-idx', String(i));
                        texts.push(t);
                        idxs.push(i);
                    }
                    return [texts, idxs];
                }"""
            )
            return data[0], data[1]

        def _wait_for_options(max_ms: int) -> tuple[list[str], list[int]]:
            deadline_steps = max(1, max_ms // 200)
            for _ in range(deadline_steps):
                texts, idxs = _read_scoped_options()
                if texts:
                    return texts, idxs
                hp.wait_for_timeout(200)
            return _read_scoped_options()

        # Filter queries: prefer individual short terms over a comma-joined list like "White, European"
        filter_terms = [c for c in candidates if "," not in c] or candidates
        if type_query:
            try:
                combo_loc.fill(type_query)
            except Exception:
                pass
            visible_texts, visible_indices = _wait_for_options(async_wait_ms or 1000)
        else:
            visible_texts, visible_indices = _read_scoped_options()
            if not visible_texts and (async_wait_ms > 0 or filter_terms):
                if filter_terms:
                    try:
                        combo_loc.fill(filter_terms[0])
                    except Exception:
                        pass
                visible_texts, visible_indices = _wait_for_options(async_wait_ms or 400)

        # Try filtering by each candidate term if initial options didn't match
        pick_idx = _pick_best_option_index(visible_texts, candidates)
        if pick_idx is None and filter_terms:
            for term in filter_terms:
                try:
                    combo_loc.fill(term)
                    visible_texts, visible_indices = _wait_for_options(async_wait_ms or 300)
                    pick_idx = _pick_best_option_index(visible_texts, [term] + candidates)
                    if pick_idx is not None:
                        break
                except Exception:
                    continue

        if pick_idx is None:
            try:
                combo_loc.fill("")
            except Exception:
                pass
            try:
                hp.keyboard.press("Escape")
                combo_loc.blur()
            except Exception:
                pass
            return False

        chosen_idx = visible_indices[pick_idx]
        chosen_text = visible_texts[pick_idx]
        target_opt = page.locator(f'[data-jobpilot-opt-idx="{chosen_idx}"]').first
        target_opt.click(timeout=1800)
        hp.wait_for_timeout(120)
        filled.append({"field": label, "selector": "combobox", "value_preview": chosen_text[:80]})
        return True
    except Exception:
        try:
            hp.keyboard.press("Escape")
            combo_loc.blur()
        except Exception:
            pass
        return False


def _try_choose_radio_or_button(
    container: Any,
    candidates: list[str],
    label: str,
    filled: list[dict[str, str]],
) -> bool:
    """Click a matching radio input or Ashby-style Yes/No pill button inside a container."""
    try:
        radios = container.locator('input[type="radio"]')
        if radios.count() > 0:
            # Skip if already answered
            for i in range(radios.count()):
                if radios.nth(i).is_checked():
                    return True
            labels_text: list[str] = []
            for i in range(radios.count()):
                lbl = radios.nth(i).evaluate(
                    """el => {
                        const l = el.closest('label') || (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`));
                        return l ? (l.textContent || '').trim() : (el.value || '');
                    }"""
                )
                labels_text.append(str(lbl or "").strip())
            idx = _pick_best_option_index(labels_text, candidates)
            if idx is not None:
                try:
                    radios.nth(idx).check(timeout=1000)
                except Exception:
                    radios.nth(idx).click(force=True, timeout=1000)
                filled.append({"field": label, "selector": "radio", "value_preview": labels_text[idx][:80]})
                return True

        buttons = container.locator('button[type="button"], button:not([type="submit"])')
        if buttons.count() > 0 and buttons.count() <= 6:
            btn_texts = [(buttons.nth(i).inner_text() or "").strip() for i in range(buttons.count())]
            idx = _pick_best_option_index(btn_texts, candidates)
            if idx is not None:
                buttons.nth(idx).click(timeout=1000)
                filled.append({"field": label, "selector": "button-choice", "value_preview": btn_texts[idx][:80]})
                return True
    except Exception:
        pass
    return False


def _fill_matched_control(
    page: Any,
    loc: Any,
    text_value: str,
    choice_candidates: list[str],
    label: str,
    filled: list[dict[str, str]],
) -> bool:
    """Fill a Playwright locator regardless of whether it's a text input, textarea, select, or combobox."""
    try:
        tag = (loc.evaluate("el => el.tagName.toLowerCase()") or "")
        role = (loc.get_attribute("role") or "").lower()
        aria_popup = (loc.get_attribute("aria-haspopup") or "").lower()
        itype = (loc.get_attribute("type") or "").lower()

        if tag == "select":
            return _try_select_native(loc, choice_candidates, label, filled)
        if role == "combobox" or aria_popup == "listbox":
            return _try_select_combobox(page, loc, choice_candidates, label, filled)
        if tag in ("input", "textarea") and itype not in ("file", "checkbox", "radio", "submit", "button", "hidden"):
            if not text_value:
                return False
            if not _is_field_empty(loc):
                return True
            loc.fill(text_value)
            filled.append({"field": label, "selector": f"label:{label}", "value_preview": text_value[:80]})
            return True
    except Exception:
        pass
    return False


def _try_answer_by_label(
    page: Any,
    pattern: str,
    value: str,
    label: str,
    filled: list[dict[str, str]],
    *,
    choices: list[str] | None = None,
    include_description: bool = False,
) -> bool:
    """Find a visible control matching `pattern` (via label, field wrapper, or fieldset) and fill it."""
    if not value and not choices:
        return False
    choice_candidates = choices or ([value] if value else [])
    regex = re.compile(pattern, re.IGNORECASE)

    # 1. Direct Playwright get_by_label lookup (handles htmlFor/aria-label/wrapping label)
    try:
        matches = page.get_by_label(regex)
        count = min(matches.count(), 4)
        for i in range(count):
            loc = matches.nth(i)
            try:
                if loc.is_visible(timeout=250):
                    if _fill_matched_control(page, loc, value, choice_candidates, label, filled):
                        return True
            except Exception:
                continue
    except Exception:
        pass

    # 2. Field wrapper / fieldset scan (handles Greenhouse React-Select & Ashby button groups)
    try:
        containers = page.locator("fieldset, div.field, div.select, div[class*='field'], div[class*='question']")
        total = min(containers.count(), 120)
        for i in range(total):
            box = containers.nth(i)
            try:
                lbl_el = box.locator("> label, > legend, > div > label").first
                if lbl_el.count() == 0:
                    continue
                lbl_text = (lbl_el.inner_text(timeout=150) or "").strip()
                if include_description:
                    desc_parts: list[str] = []
                    desc_el = box.locator(".ashby-application-form-question-description, [class*='description'], .help-text").first
                    if desc_el.count() > 0:
                        d_txt = (desc_el.inner_text(timeout=150) or "").strip()
                        if d_txt:
                            desc_parts.append(d_txt)
                    # Greenhouse v2 renders `{input.id}-description` outside `.select` as a sibling div
                    if not desc_parts:
                        sib_desc = lbl_el.evaluate(
                            """l => {
                                const fid = l.getAttribute('for');
                                if (!fid) return '';
                                const d1 = document.getElementById(fid + '-description');
                                if (d1 && (d1.textContent || '').trim()) return d1.textContent.trim();
                                const ctrl = document.getElementById(fid);
                                const ad = ctrl && ctrl.getAttribute('aria-describedby');
                                if (ad) {
                                    for (const id of ad.split(/\\s+/)) {
                                        const el = document.getElementById(id);
                                        if (el && (el.textContent || '').trim()) return el.textContent.trim();
                                    }
                                }
                                return '';
                            }"""
                        )
                        if sib_desc:
                            desc_parts.append(str(sib_desc).strip())
                    if desc_parts:
                        lbl_text = f"{lbl_text} {' '.join(desc_parts)}".strip()
                if not lbl_text or not regex.search(lbl_text):
                    continue
                ctrl = box.locator(
                    'input[role="combobox"], [aria-haspopup="listbox"], select, textarea, '
                    'input:not([type="hidden"]):not([type="file"]):not([type="checkbox"]):not([type="radio"])'
                ).first
                if ctrl.count() > 0 and ctrl.is_visible(timeout=200):
                    if _fill_matched_control(page, ctrl, value, choice_candidates, label, filled):
                        return True
                if _try_choose_radio_or_button(box, choice_candidates, label, filled):
                    return True
            except Exception:
                continue
    except Exception:
        pass

    return False


def _try_fill_by_label(page: Any, pattern: str, value: str, label: str, filled: list[dict[str, str]]) -> bool:
    """Backward-compatible wrapper around _try_answer_by_label for text inputs and textareas."""
    return _try_answer_by_label(page, pattern, value, label, filled)


def _try_upload_file(page: Any, selectors: list[str], file_path: str, label: str, filled: list[dict[str, str]], *, label_pattern: str = "") -> bool:
    if not file_path or not Path(file_path).exists():
        return False
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.set_input_files(file_path)
                filled.append({"field": label, "selector": sel, "value_preview": Path(file_path).name})
                return True
        except Exception:
            continue
    if label_pattern:
        try:
            loc = page.get_by_label(re.compile(label_pattern, re.IGNORECASE)).first
            if loc.count() > 0:
                tag = (loc.evaluate("el => el.tagName.toLowerCase()") or "")
                itype = (loc.get_attribute("type") or "").lower()
                if tag == "input" and itype == "file":
                    loc.set_input_files(file_path)
                    filled.append({"field": label, "selector": f"label~/{label_pattern}/", "value_preview": Path(file_path).name})
                    return True
        except Exception:
            pass
    return False


def _collect_unfilled_fields(page: Any) -> list[str]:
    """Scan the form for visible, still-empty fields/questions so JobPilot can report them cleanly."""
    try:
        items = page.evaluate(
            """() => {
                const seen = new Set();
                const out = [];
                const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
                const isVisible = (el) => {
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) return false;
                    const style = window.getComputedStyle(el);
                    return style.visibility !== 'hidden' && style.display !== 'none';
                };
                const getLabel = (el) => {
                    const aria = el.getAttribute('aria-label');
                    if (aria && clean(aria)) return clean(aria);
                    if (el.id) {
                        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                        if (l && clean(l.textContent)) return clean(l.textContent);
                    }
                    const wrap = el.closest('label');
                    if (wrap && clean(wrap.textContent)) return clean(wrap.textContent);
                    const box = el.closest('fieldset, .field, .application-question, [class*="field"], [class*="question"]');
                    if (box) {
                        const l = box.querySelector('legend, label, .application-label');
                        if (l && clean(l.textContent)) return clean(l.textContent);
                    }
                    return clean(el.getAttribute('placeholder') || el.name || '');
                };

                const push = (label) => {
                    let lbl = clean(label).slice(0, 140);
                    if (!lbl || lbl.length < 2) return;
                    const low = lbl.toLowerCase();
                    if (low === 'search' || low.includes('recaptcha') || low.includes('hcaptcha') || low.includes('turnstile')) return;
                    if (seen.has(low)) return;
                    seen.add(low);
                    out.push(lbl);
                };

                // Inputs, textareas, selects, comboboxes
                document.querySelectorAll('input, textarea, select').forEach(el => {
                    if (!isVisible(el)) return;
                    if (el.disabled || el.readOnly) return;
                    const tag = el.tagName.toLowerCase();
                    const type = (el.type || 'text').toLowerCase();
                    if (['hidden', 'submit', 'button', 'reset', 'image', 'file', 'radio', 'checkbox'].includes(type)) return;
                    const role = (el.getAttribute('role') || '').toLowerCase();
                    if (role === 'combobox') {
                        const ctrl = el.closest('.select__control, [class*="select__control"], [class*="combobox"]') || el.parentElement;
                        const singleVal = ctrl && ctrl.querySelector('.select__single-value, [class*="single-value"], [class*="singleValue"]');
                        const hasVal = singleVal && clean(singleVal.textContent);
                        if (!hasVal && !clean(el.value)) push(getLabel(el));
                        return;
                    }
                    if (!clean(el.value)) {
                        push(getLabel(el));
                    }
                });

                // Fieldsets with unchecked radio/checkbox groups
                document.querySelectorAll('fieldset').forEach(fs => {
                    if (!isVisible(fs)) return;
                    const choices = fs.querySelectorAll('input[type="radio"], input[type="checkbox"]');
                    if (choices.length === 0) return;
                    const anyChecked = Array.from(choices).some(c => c.checked);
                    if (!anyChecked) {
                        const legend = fs.querySelector('legend, label');
                        if (legend) push(legend.textContent);
                    }
                });

                return out.slice(0, 25);
            }"""
        )
        return items if isinstance(items, list) else []
    except Exception:
        return []


_MONTH_NAMES = {
    "jan": "January", "january": "January", "01": "January", "1": "January",
    "feb": "February", "february": "February", "02": "February", "2": "February",
    "mar": "March", "march": "March", "03": "March", "3": "March",
    "apr": "April", "april": "April", "04": "April", "4": "April",
    "may": "May", "05": "May", "5": "May",
    "jun": "June", "june": "June", "06": "June", "6": "June",
    "jul": "July", "july": "July", "07": "July", "7": "July",
    "aug": "August", "august": "August", "08": "August", "8": "August",
    "sep": "September", "sept": "September", "september": "September", "09": "September", "9": "September",
    "oct": "October", "october": "October", "10": "October",
    "nov": "November", "november": "November", "11": "November",
    "dec": "December", "december": "December", "12": "December",
}

_US_STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "DC": "District of Columbia",
}


def _location_candidates(location: str, country: str = "United States") -> list[str]:
    loc = (location or "").strip()
    if not loc:
        return []
    out: list[str] = []
    m = re.match(r"^([^,]+),\s*([A-Z]{2})$", loc)
    if m:
        city = m.group(1).strip()
        state = _US_STATE_NAMES.get(m.group(2).upper(), m.group(2).upper())
        out.append(f"{city}, {state}, {country or 'United States'}")
        out.append(f"{city}, {state}")
        out.append(loc)
        out.append(city)
    else:
        out.append(loc)
    return out


def _how_did_you_hear_candidates(raw_value: str) -> list[str]:
    base = _expand_choice_candidates(raw_value)
    low = (raw_value or "").lower()
    if any(k in low for k in ("career", "company site", "company website")):
        for alias in ("Career Page", "Careers Page", "Company Career Page", "Company Careers Page", "Company Website", "Careers", "Job Board"):
            if alias.lower() not in {x.lower() for x in base}:
                base.append(alias)
    return base


def _veteran_candidates(raw_value: str) -> list[str]:
    """Expand veteran status phrasing across ATS variants (e.g. 'No, I am not a veteran' vs 'I am not a protected veteran')."""
    base = _expand_choice_candidates(raw_value)
    low = (raw_value or "").lower()
    if any(k in low for k in ("not a protected veteran", "not a veteran", "non-veteran")) or low == "no":
        for alias in ("I am not a protected veteran", "No, I am not a veteran", "I am not a veteran", "Not a veteran", "No"):
            if alias.lower() not in {x.lower() for x in base}:
                base.append(alias)
    return base


def _clean_company_name(raw_company: str) -> str:
    """Strip trailing URL parentheticals like 'ProjectName (project.example.com)' -> 'ProjectName'."""
    name = (raw_company or "").strip()
    name = re.sub(r"\s*\([^)]*(?:\.[a-z]{2,}|https?://)[^)]*\)\s*$", "", name, flags=re.IGNORECASE).strip()
    return name


def _parse_single_date_part(part: str) -> tuple[str, str]:
    """Parse one side of a date range into (full_month_name_or_empty, 4_digit_year_or_empty)."""
    s = (part or "").strip()
    if not s:
        return "", ""
    # e.g. "08/2024" or "8/2024"
    m_slash = re.match(r"^(\d{1,2})/(\d{4})$", s)
    if m_slash:
        return _MONTH_NAMES.get(m_slash.group(1), ""), m_slash.group(2)
    # e.g. "Aug 2024" or "September 2026"
    m_my = re.match(r"^([A-Za-z]+)\.?\s+(\d{4})$", s)
    if m_my:
        return _MONTH_NAMES.get(m_my.group(1).lower(), ""), m_my.group(2)
    # e.g. "2023"
    m_y = re.match(r"^(\d{4})$", s)
    if m_y:
        return "", m_y.group(1)
    return "", ""


def _parse_experience_dates(dates_str: str) -> tuple[str, str, str, str, bool]:
    """Parse 'Aug 2024 – Sep 2026' or '2023 – 2024' into (start_month, start_year, end_month, end_year, is_current)."""
    raw = (dates_str or "").strip()
    if not raw:
        return "", "", "", "", False
    parts = re.split(r"\s*(?:–|—|-|\bto\b)\s*", raw, maxsplit=1, flags=re.IGNORECASE)
    start_m, start_y = _parse_single_date_part(parts[0])
    if len(parts) < 2:
        return start_m, start_y, "", "", False
    end_raw = parts[1].strip()
    if re.search(r"\b(present|current|now)\b", end_raw, re.IGNORECASE):
        return start_m, start_y, "", "", True
    end_m, end_y = _parse_single_date_part(end_raw)
    return start_m, start_y, end_m, end_y, False


def _click_employment_add_another(root: Any) -> bool:
    """Click the 'Add another' button scoped strictly to the Employment section (never Education)."""
    try:
        found = root.evaluate(
            """() => {
                document.querySelectorAll('[data-jobpilot-add-exp]').forEach(n => n.removeAttribute('data-jobpilot-add-exp'));
                const startEl = document.getElementById('company-name-0');
                if (!startEl) return false;
                let cur = startEl.parentElement;
                while (cur && cur !== document.body) {
                    const hasSchool = !!cur.querySelector('#school--0, input[id^="school--"]');
                    if (!hasSchool) {
                        const btns = Array.from(cur.querySelectorAll('button')).filter(b =>
                            /^\\s*add\\s+another\\s*$/i.test((b.innerText || b.textContent || '').trim())
                        );
                        if (btns.length === 1) {
                            btns[0].setAttribute('data-jobpilot-add-exp', '1');
                            return true;
                        }
                    }
                    cur = cur.parentElement;
                }
                return false;
            }"""
        )
        if not found:
            return False
        btn = root.locator('[data-jobpilot-add-exp="1"]').first
        btn.scroll_into_view_if_needed(timeout=1500)
        btn.click(timeout=2000)
        _host_page(root).wait_for_timeout(350)
        return True
    except Exception:
        return False


def _fill_greenhouse_experience(root: Any, profile: CandidateProfile, filled: list[dict[str, str]]) -> None:
    """Fill all work history entries in Greenhouse v2 Employment repeater, clicking 'Add another' as needed."""
    exps = profile.experience_json if isinstance(profile.experience_json, list) else []
    if not exps:
        return
    try:
        if root.locator("#company-name-0").count() == 0:
            return
    except Exception:
        return

    hp = _host_page(root)
    for idx, exp in enumerate(exps[:8]):
        if not isinstance(exp, dict):
            continue
        company = _clean_company_name(str(exp.get("company") or ""))
        title = str(exp.get("title") or "").strip()
        dates_str = str(exp.get("dates") or "").strip()
        if not company and not title:
            continue

        if idx > 0 and root.locator(f"#company-name-{idx}").count() == 0:
            if not _click_employment_add_another(root):
                break
            try:
                root.locator(f"#company-name-{idx}").wait_for(state="visible", timeout=2500)
            except Exception:
                hp.wait_for_timeout(350)
            if root.locator(f"#company-name-{idx}").count() == 0:
                break

        prefix = f"Experience {idx + 1} ({company or title})"
        _try_fill_selectors(root, [f"#company-name-{idx}"], company, f"{prefix} Company", filled, only_if_empty=True)
        _try_fill_selectors(root, [f"#title-{idx}"], title, f"{prefix} Title", filled, only_if_empty=True)

        start_m, start_y, end_m, end_y, is_current = _parse_experience_dates(dates_str)
        if start_m:
            sm_loc = root.locator(f"#start-date-month-{idx}").first
            if sm_loc.count() > 0:
                _try_select_combobox(root, sm_loc, [start_m], f"{prefix} Start Month", filled)
        if start_y:
            _try_fill_selectors(root, [f"#start-date-year-{idx}"], start_y, f"{prefix} Start Year", filled, only_if_empty=True)

        if is_current:
            chk = root.locator(f'input[type="checkbox"][name="current-role-{idx}"], #current-role-{idx}_1').first
            try:
                if chk.count() > 0 and not chk.is_checked():
                    chk.check(timeout=1200)
                    filled.append({"field": f"{prefix} Current Role", "selector": "checkbox", "value_preview": "Checked"})
            except Exception:
                pass
        else:
            if end_m:
                em_loc = root.locator(f"#end-date-month-{idx}").first
                if em_loc.count() > 0:
                    _try_select_combobox(root, em_loc, [end_m], f"{prefix} End Month", filled)
            if end_y:
                _try_fill_selectors(root, [f"#end-date-year-{idx}"], end_y, f"{prefix} End Year", filled, only_if_empty=True)


_COLLEGE_DEGREE_RE = re.compile(
    r"\b(bachelor|associate|master|doctor|ph\.?d|m\.?b\.?a|j\.?d|b\.?s\.?|b\.?a\.?|m\.?s\.?|m\.?a\.?|degree)\b",
    re.IGNORECASE,
)
_NON_DEGREE_RE = re.compile(
    r"\b(non[- ]?degree|no\s+degree|bootcamp|certificate|certification|program|self[- ]?taught|high\s+school|ged)\b",
    re.IGNORECASE,
)


def _candidate_has_college_degree(profile: CandidateProfile) -> bool:
    """Return True only if profile.education_json includes a college/university degree."""
    edu_list = profile.education_json if isinstance(profile.education_json, list) else []
    for item in edu_list:
        if not isinstance(item, dict):
            continue
        degree = str(item.get("degree") or "").strip()
        if not degree:
            continue
        if _NON_DEGREE_RE.search(degree):
            continue
        if _COLLEGE_DEGREE_RE.search(degree):
            return True
    return False


def _detect_required_degree_blocker(root: Any, profile: CandidateProfile) -> str | None:
    """Flag applications with required college/university education fields when candidate has no degree."""
    if _candidate_has_college_degree(profile):
        return None
    try:
        req_labels = root.evaluate(
            """() => {
                const hits = [];
                for (const id of ['school--0', 'degree--0', 'discipline--0']) {
                    const el = document.getElementById(id);
                    if (!el) continue;
                    const lblEl = document.querySelector(`label[for="${CSS.escape(id)}"]`);
                    const lbl = (lblEl ? lblEl.innerText : '').replace(/\\s+/g, ' ').trim();
                    const isReq = el.required || el.getAttribute('aria-required') === 'true' || lbl.includes('*');
                    if (isReq) hits.push(lbl || id);
                }
                return hits;
            }"""
        )
        if req_labels:
            joined = ", ".join(req_labels)
            return (
                f"Cannot apply — required college/university education field(s) ({joined}), "
                "and your profile lists no college degree."
            )
    except Exception:
        pass
    return None


def _country_candidates(country: str) -> list[str]:
    c = (country or "").strip()
    if not c:
        return []
    low = c.lower()
    if low in ("us", "usa", "united states", "united states of america"):
        return ["United States", "United States +1", "United States of America", "USA", "US"]
    return [c]


def _open_browser_context(playwright: Any, *, headed: bool) -> tuple[Any, Any]:
    """Open a Playwright BrowserContext.

    Headed sessions use a persistent Chromium profile under `data/browser_profile`
    so ATS cookies and logins persist across applications. Falls back cleanly to a
    temporary context if the profile directory is locked or in headless dry-runs.
    """
    executable = _resolve_chrome_executable()
    launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
    viewport = {"width": 1280, "height": 900}

    if headed:
        profile_dir = Path(getattr(settings, "BROWSER_PROFILE_DIR", Path(settings.DATA_DIR) / "browser_profile"))
        profile_dir.mkdir(parents=True, exist_ok=True)
        ctx_kwargs: dict[str, Any] = {
            "user_data_dir": str(profile_dir),
            "headless": False,
            "viewport": viewport,
            "args": launch_args,
        }
        if executable:
            ctx_kwargs["executable_path"] = executable
        try:
            ctx = playwright.chromium.launch_persistent_context(**ctx_kwargs)
            return ctx, None
        except Exception as exc:
            logger.warning("Persistent Chromium profile unavailable (%s); falling back to temporary context.", exc)

    launch_kwargs: dict[str, Any] = {"headless": not headed, "args": launch_args}
    if executable:
        launch_kwargs["executable_path"] = executable
    browser = playwright.chromium.launch(**launch_kwargs)
    ctx = browser.new_context(viewport=viewport)
    return ctx, browser


def _wait_for_browser_close(context: Any) -> None:
    """Keep the browser open without blocking on terminal stdin until the user closes all tabs."""
    while True:
        try:
            pages = context.pages
            if not pages:
                break
            pages[0].wait_for_timeout(500)
        except Exception:
            break


def _prefill_single_page(
    page: Any,
    job: Job,
    packet: TailoredPacket | None,
    profile: CandidateProfile,
    url: str,
    shot_path: Path,
) -> dict[str, Any]:
    """Navigate and pre-fill one page without touching Django ORM inside Playwright's loop."""
    first_name, last_name = _split_name(profile.full_name)
    answers = profile.common_answers_json if isinstance(profile.common_answers_json, dict) else {}
    filled: list[dict[str, str]] = []
    missing: list[str] = []
    saved_shot = ""

    country = str(answers.get("country") or "United States").strip()
    country_opts = _country_candidates(country)
    is_us = country.lower() in ("us", "usa", "united states", "united states of america")

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        host_page, root, form_found = _open_application_form(page)

        blocker = _detect_captcha_or_login(host_page)
        if not blocker and root is not host_page:
            blocker = _detect_captcha_or_login(root)

        # 1. Core identity fields (Greenhouse, Lever, Ashby, semantic HTML)
        name_ok = _try_fill_selectors(
            root,
            ['#first_name', 'input[name="first_name"]', 'input[name="firstName"]', 'input[autocomplete="given-name"]'],
            first_name,
            "First Name",
            filled,
        )
        last_ok = _try_fill_selectors(
            root,
            ['#last_name', 'input[name="last_name"]', 'input[name="lastName"]', 'input[autocomplete="family-name"]'],
            last_name,
            "Last Name",
            filled,
        )
        if not (name_ok and last_ok):
            _try_fill_selectors(
                root,
                ['input[name="name"]', '#name', 'input[autocomplete="name"]', 'input[name="_systemfield_name"]'],
                profile.full_name,
                "Full Name",
                filled,
            ) or _try_answer_by_label(root, r"full\s*name|your\s*name", profile.full_name, "Full Name", filled)

        preferred_first = str(answers.get("preferred_first_name") or "").strip()
        if preferred_first:
            _try_answer_by_label(root, r"preferred\s*(?:first\s*)?name", preferred_first, "Preferred First Name", filled)

        _try_fill_selectors(
            root,
            ['#email', 'input[name="email"]', 'input[type="email"]', 'input[name="_systemfield_email"]'],
            profile.email,
            "Email",
            filled,
        ) or _try_answer_by_label(root, r"email", profile.email, "Email", filled)

        # Phone Country code combobox (Greenhouse v2 puts Country* right beside Phone*)
        if country_opts:
            _try_answer_by_label(root, r"^country\s*\*?$", country, "Country (Phone)", filled, choices=country_opts)

        if profile.phone:
            _try_fill_selectors(root, ['#phone', 'input[name="phone"]', 'input[type="tel"]'], profile.phone, "Phone", filled) \
                or _try_answer_by_label(root, r"phone", profile.phone, "Phone", filled)

        if profile.location:
            loc_filled = False
            cand_loc = root.locator("#candidate-location").first
            if cand_loc.count() > 0:
                try:
                    role = (cand_loc.get_attribute("role") or "").lower()
                    if role == "combobox":
                        loc_filled = _try_select_combobox(
                            root,
                            cand_loc,
                            _location_candidates(profile.location, country),
                            "Location (City)",
                            filled,
                            async_wait_ms=1200,
                            type_query=profile.location,
                        )
                except Exception:
                    loc_filled = False
            if not loc_filled:
                _try_fill_selectors(
                    root,
                    ['input[name="location"]', '#location', '#candidate-location', 'input[name="org"]'],
                    profile.location,
                    "Location",
                    filled,
                ) or _try_answer_by_label(
                    root,
                    r"^(?:current\s+)?(?:location|city)(?:\s*\(city\))?(?:\s*\*)?$",
                    profile.location,
                    "Location",
                    filled,
                    choices=_location_candidates(profile.location, country),
                )

        # 1b. Work experience repeater (Greenhouse v2 Employment section)
        _fill_greenhouse_experience(root, profile, filled)

        # 2. Profile links
        _try_fill_selectors(
            root,
            ['input[name*="linkedin" i]', 'input[id*="linkedin" i]', 'input[name="urls[LinkedIn]"]'],
            profile.linkedin_url,
            "LinkedIn URL",
            filled,
        ) or _try_answer_by_label(root, r"linkedin", profile.linkedin_url, "LinkedIn URL", filled)

        _try_fill_selectors(
            root,
            ['input[name*="github" i]', 'input[id*="github" i]', 'input[name="urls[GitHub]"]'],
            profile.github_url,
            "GitHub URL",
            filled,
        ) or _try_answer_by_label(root, r"github", profile.github_url, "GitHub URL", filled)

        other_link_url = _pick_other_link_url(job, profile)
        if other_link_url:
            _try_fill_selectors(
                root,
                ['input[name*="portfolio" i]', 'input[name*="website" i]', 'input[name="urls[Portfolio]"]'],
                other_link_url,
                "Portfolio / Other Link",
                filled,
            ) or _try_answer_by_label(
                root,
                r"portfolio|personal\s*website|website|other\s*link",
                other_link_url,
                "Portfolio / Other Link",
                filled,
                include_description=True,
            )

        # 3. Upload tailored resume & cover letter PDFs
        if packet and packet.resume_pdf_path:
            _try_upload_file(
                root,
                [
                    'input[type="file"][name*="resume" i]',
                    'input[type="file"][id*="resume" i]',
                    'input[type="file"][data-field="resume"]',
                    'input[type="file"]',
                ],
                packet.resume_pdf_path,
                "Resume PDF",
                filled,
                label_pattern=r"resume|cv",
            )

        if packet and packet.cover_letter_pdf_path:
            cl_ok = _try_upload_file(
                root,
                ['input[type="file"][name*="cover" i]', 'input[type="file"][id*="cover" i]'],
                packet.cover_letter_pdf_path,
                "Cover Letter PDF",
                filled,
                label_pattern=r"cover\s*letter",
            )
            if not cl_ok and packet.cover_letter_text:
                _try_fill_selectors(
                    root,
                    ['textarea[name*="cover" i]', 'textarea[id*="cover" i]', 'textarea[name="comments"]'],
                    packet.cover_letter_text,
                    "Cover Letter Text",
                    filled,
                ) or _try_answer_by_label(root, r"cover\s*letter|additional\s*info", packet.cover_letter_text, "Cover Letter Text", filled)

        # 4. Repeatable Greenhouse / Ashby / Lever questions from common_answers_json
        sponsor_choice = "Yes" if profile.needs_sponsorship else "No"
        _try_answer_by_label(
            root,
            r"require\s+(?:immigration\s+support\s+or\s+)?(?:visa\s+)?sponsorship|"
            r"need\s+(?:immigration\s+support|sponsorship)|"
            r"sponsorship\s+(?:for\s+a\s+visa|now\s+or\s+in\s+the\s+future|to\s+continue\s+working)",
            sponsor_choice,
            "Visa Sponsorship",
            filled,
            choices=[sponsor_choice],
        )

        auth_choice = "Yes" if is_us else ""
        if auth_choice:
            _try_answer_by_label(
                root,
                r"legally\s+authorized\s+to\s+work|authorized\s+to\s+work\s+in\s+the\s+(?:us|u\.s\.|united states)|"
                r"eligible\s+to\s+work\s+legally|legally\s+eligible\s+to\s+work|work\s+authorization",
                profile.work_authorization,
                "Work Authorization",
                filled,
                choices=[auth_choice, profile.work_authorization],
            )
            # "open to candidates located in Canada or the US. Are you currently living in..."
            _try_answer_by_label(
                root,
                r"(?:currently\s+living\s+in|located\s+in|planning\s+to\s+work\s+from).*(?:united states|\bus\b|u\.s\.)|"
                r"(?:united states|\bus\b|u\.s\.).*(?:currently\s+living|residing|located|work\s+from)",
                "Yes",
                "US Residency Eligible",
                filled,
                choices=["Yes"],
            )

            # Time-zone eligibility questions (e.g. Ashby "Are you in an Americas time zone?")
            _try_answer_by_label(
                root,
                r"\b(?:americas?|north\s+american?|us|u\.s\.|pacific)\s+time\s*zone\b",
                "Yes",
                "Americas Time Zone",
                filled,
                choices=["Yes"],
            )
            _try_answer_by_label(
                root,
                r"\b(?:european|eu|emea|apac|asia|australia)\s+time\s*zone\b",
                "No",
                "Non-Americas Time Zone",
                filled,
                choices=["No"],
            )

        if country_opts:
            _try_answer_by_label(
                root,
                r"country\s+of\s+residence|current\s+country|(?:which|what)\s+country\s+(?:do\s+you|are\s+you)\s+(?:reside|located|based|live|living)",
                country,
                "Country of Residence",
                filled,
                choices=country_opts,
                include_description=True,
            )

        prev_worked = str(answers.get("previously_worked") or "").strip()
        if prev_worked:
            _try_answer_by_label(
                root,
                r"previously\s+worked|previously\s+been\s+employed|worked\s+at\s+or\s+consulted|former\s+employee|ever\s+worked\s+(?:for|at)",
                prev_worked,
                "Previously Worked Here",
                filled,
                choices=[prev_worked],
            )

        over_18 = str(answers.get("over_18") or "").strip()
        if over_18:
            _try_answer_by_label(
                root,
                r"at\s+least\s+18|18\s+years\s+of\s+age|18\s+or\s+older",
                over_18,
                "At least 18",
                filled,
                choices=[over_18],
            )

        gov_official = str(answers.get("government_official") or "").strip()
        if gov_official:
            _try_answer_by_label(
                root,
                r"are\s+you\s+a\s+current\s+government\s+official|government\s+official\s+in\s+the\s+last",
                gov_official,
                "Government Official (Self)",
                filled,
                choices=[gov_official],
            )
            _try_answer_by_label(
                root,
                r"(?:close\s+)?relative\s+of\s+a\s+government\s+official",
                gov_official,
                "Government Official (Relative)",
                filled,
                choices=[gov_official],
            )

        conflict = str(answers.get("conflict_of_interest") or "").strip()
        if conflict:
            _try_answer_by_label(
                root,
                r"conflict\s+of\s+interest|significant\s+financial\s+interest",
                conflict,
                "Conflict of Interest",
                filled,
                choices=[conflict],
            )
            _try_answer_by_label(
                root,
                r"referred\s+to\s+this\s+position\s+by\s+a\s+senior\s+leader|institutional\s+client",
                conflict,
                "Institutional Referral",
                filled,
                choices=[conflict],
            )

        ai_tools_usage = str(answers.get("ai_tools_usage") or "").strip()
        if ai_tools_usage:
            _try_answer_by_label(
                root,
                r"best\s+describes\s+how\s+you\s+use\s+ai\s+tools|how\s+do\s+you\s+use\s+ai\s+tools",
                ai_tools_usage,
                "AI Tools Usage",
                filled,
                choices=[
                    ai_tools_usage,
                    "I design or automate workflows with AI tools",
                    "automate workflows with AI tools",
                ],
            )

        non_compete = str(answers.get("non_compete") or "").strip()
        if non_compete:
            _try_answer_by_label(
                root,
                r"employment\s+agreements?|post-employment\s+restrictions?|non-?compete|non-?solicitation",
                non_compete,
                "Employment Agreements",
                filled,
                choices=[non_compete],
            )

        # Anchor short label fields strictly so long legal questions (e.g. "...with your current employer?") never match
        for key, pat, lbl in (
            ("current_company", r"^(?:what\s+is\s+your\s+)?(?:current|most\s+recent)\s+(?:company|employer)(?:\s+name)?(?:\s*\*)?$|^company(?:\s+name)?(?:\s*\*)?$", "Current Company"),
            ("current_title", r"^(?:what\s+is\s+your\s+)?(?:current|most\s+recent)\s+(?:job\s+)?(?:title|role|position)(?:\s*\*)?$", "Current Title"),
            ("willing_to_relocate", r"willing\s+to\s+relocate|open\s+to\s+relocat", "Willing to Relocate"),
            ("how_did_you_hear", r"how\s+did\s+you\s+hear|where\s+did\s+you\s+(?:hear|find)", "How Did You Hear"),
            ("start_date", r"start\s+date|earliest\s+start|when\s+can\s+you\s+start|^availability(?:\s*\*)?$", "Start Date"),
            ("pronouns", r"^(?:preferred\s+)?pronouns(?:\s*\*)?$", "Pronouns"),
            ("eeo_gender", r"^(?:what\s+is\s+your\s+)?gender(?:\s+identity)?(?:\s*\*)?$|\bselect\s+your\s+gender\b|\bidentify\s+(?:my|your)\s+gender\b", "EEO Gender"),
            ("eeo_ethnicity", r"\b(?:identify\s+your\s+race|race(?:\s*/\s*ethnicity)?|ethnicity)\b", "EEO Race/Ethnicity"),
            ("eeo_veteran", r"veteran\s+status|protected\s+veteran", "EEO Veteran Status"),
            ("eeo_disability", r"disability\s+status|voluntary\s+self-identification\s+of\s+disability|\bi\s+have\s+a\s+disability\b", "EEO Disability Status"),
        ):
            val = str(answers.get(key) or "").strip()
            if val:
                if key == "how_did_you_hear":
                    cands = _how_did_you_hear_candidates(val)
                elif key == "eeo_veteran":
                    cands = _veteran_candidates(val)
                else:
                    cands = _expand_choice_candidates(val)
                _try_answer_by_label(root, pat, val, lbl, filled, choices=cands)

        # 5. Tailored Q&A answers (why this role, salary expectation, plus any drafted custom questions)
        if packet and isinstance(packet.form_answers_json, list):
            for qa in packet.form_answers_json:
                q_raw = str(qa.get("question", "")).strip()
                q_text = q_raw.lower()
                a_text = str(qa.get("answer", "")).strip()
                if not a_text:
                    continue
                if qa.get("custom") and len(q_raw) >= 6:
                    clean_q = re.sub(r"\s*\*+\s*$", "", q_raw).strip()
                    _try_answer_by_label(root, re.escape(clean_q), a_text, f"Drafted Q&A: {clean_q[:32]}", filled)
                elif "why" in q_text or "interested" in q_text:
                    _try_answer_by_label(
                        root,
                        r"why.*(?:company|role|interested|work\s+here|join\s+us)|what\s+excites\s+you",
                        a_text,
                        "Why this role",
                        filled,
                    )
                elif "salary" in q_text or "compensation" in q_text:
                    _try_answer_by_label(root, r"salary|compensation|pay expectation", a_text, "Salary expectation", filled)

        # 6. User-saved custom rules (self-improving loop: label substring -> answer)
        custom_rules = answers.get("custom_rules")
        if isinstance(custom_rules, dict):
            for rule_pat, rule_val in custom_rules.items():
                r_pat = str(rule_pat or "").strip()
                r_val = str(rule_val or "").strip()
                if r_pat and r_val:
                    _try_answer_by_label(root, re.escape(r_pat), r_val, f"Custom: {r_pat[:36]}", filled, choices=_expand_choice_candidates(r_val))

        # 6b. Flag required college/university education if candidate has no college degree
        education_blocker = _detect_required_degree_blocker(root, profile)

        # 7. Report every visible still-empty field so the user can fill or save it once
        missing = _collect_unfilled_fields(root)
        if education_blocker:
            missing = [education_blocker] + [m for m in missing if education_blocker not in m]
        if not form_found and not filled and not missing and not blocker:
            missing = ["Application form did not open automatically — click Apply Now in the browser."]

        try:
            host_page.screenshot(path=str(shot_path), full_page=True)
            saved_shot = str(shot_path)
        except Exception:
            pass

        if blocker:
            return {
                "status": "blocked_captcha",
                "notes": f"{education_blocker} {blocker}" if education_blocker else blocker,
                "filled": filled,
                "missing": missing,
                "screenshot": saved_shot,
                "education_blocker": education_blocker or "",
            }
        if not form_found and not filled:
            return {
                "status": "prefilled_paused",
                "notes": (
                    "Application form did not open automatically — click Apply Now in the browser window "
                    "to complete and submit manually."
                ),
                "filled": filled,
                "missing": missing,
                "screenshot": saved_shot,
                "education_blocker": "",
            }
        base_note = (
            f"Pre-filled {len(filled)} field(s), {len(missing)} still need your input. "
            "Paused BEFORE Submit — review carefully and submit manually."
        )
        if education_blocker:
            base_note = f"{education_blocker}\n{base_note}"
        return {
            "status": "prefilled_paused",
            "notes": base_note,
            "filled": filled,
            "missing": missing,
            "screenshot": saved_shot,
            "education_blocker": education_blocker or "",
        }
    except Exception as exc:
        return {
            "status": "failed",
            "notes": f"Playwright pre-fill error: {str(exc)[:300]}",
            "filled": filled,
            "missing": missing,
            "screenshot": saved_shot,
            "education_blocker": "",
        }


def run_prefill_session(
    job: Job,
    packet: TailoredPacket | None = None,
    profile: CandidateProfile | None = None,
    *,
    headed: bool = False,
    target_url: str | None = None,
    interactive_wait: bool = False,
    wait_for_close: bool = False,
) -> ApplicationAttempt:
    """Open target application URL with Playwright, pre-fill known fields, upload PDFs, and pause before Submit."""
    from playwright.sync_api import sync_playwright

    profile = profile or CandidateProfile.get_active()
    packet = packet or job.active_packet
    url = _resolve_direct_apply_url(job, target_url or job.effective_apply_url)
    mode = "headed" if headed else "dry_run"

    attempt = ApplicationAttempt.objects.create(
        job=job,
        packet=packet,
        mode=mode,
        status="pending",
        target_url=url[:600],
    )

    if profile is None:
        attempt.status = "failed"
        attempt.notes = "No CandidateProfile configured."
        attempt.save(update_fields=["status", "notes"])
        return attempt

    shot_dir = Path(settings.SCREENSHOTS_DIR)
    shot_dir.mkdir(parents=True, exist_ok=True)
    shot_path = shot_dir / f"attempt_{attempt.pk}.png"
    res: dict[str, Any] = {"status": "failed", "notes": "Not started", "filled": [], "missing": [], "screenshot": ""}
    mark_applied = False

    try:
        with sync_playwright() as p:
            context, browser = _open_browser_context(p, headed=headed)
            page = context.pages[0] if context.pages else context.new_page()
            res = _prefill_single_page(page, job, packet, profile, url, shot_path)

            if headed and interactive_wait:
                print("\n" + "=" * 64)
                print(f"JobPilot paused BEFORE Submit for: {job.title} @ {job.company}")
                print(f"Filled fields: {len(res['filled'])}  |  Still empty: {len(res['missing'])}")
                if res["status"] == "blocked_captcha":
                    print(f"Attention: {res['notes']}")
                print("Review the browser window, complete any remaining fields/CAPTCHAs,")
                print("and click Submit yourself when ready.")
                resp = input("Press [Enter] after submitting (or type 'skip' to keep as Ready to Apply): ").strip().lower()
                if resp != "skip":
                    mark_applied = True
            elif headed and wait_for_close:
                _wait_for_browser_close(context)

            try:
                if browser is not None:
                    browser.close()
                else:
                    context.close()
            except Exception:
                pass
    except Exception as exc:
        res["status"] = "failed"
        res["notes"] = f"Playwright pre-fill error: {str(exc)[:300]}"

    # Persist ORM changes strictly outside the sync_playwright event loop context
    attempt.screenshot_path = res["screenshot"]
    attempt.filled_fields_json = res["filled"]
    attempt.missing_fields_json = res["missing"]
    attempt.status = "completed" if mark_applied else res["status"]
    attempt.notes = res["notes"]
    attempt.save()
    edu_note = (res.get("education_blocker") or "").strip()
    if edu_note and edu_note not in (job.notes or ""):
        existing_notes = (job.notes or "").strip()
        job.notes = f"{existing_notes}\n{edu_note}".strip() if existing_notes else edu_note
        job.save(update_fields=["notes"])
    if mark_applied:
        job.status = "applied"
        job.applied_at = timezone.now()
        job.save(update_fields=["status", "applied_at"])

    return attempt


def run_batch_prefill_session(
    jobs: list[Job],
    profile: CandidateProfile | None = None,
    *,
    headed: bool = False,
    demo_base_url: str | None = None,
    interactive_wait: bool = False,
    wait_for_close: bool = False,
) -> list[ApplicationAttempt]:
    """Open ONE browser window with one tab per selected job, pre-fill all tabs, and pause before Submit."""
    from playwright.sync_api import sync_playwright

    profile = profile or CandidateProfile.get_active()
    if profile is None or not jobs:
        return []

    mode = "headed" if headed else "dry_run"
    prepared: list[tuple[ApplicationAttempt, Job, TailoredPacket | None, str]] = []
    for job in jobs:
        packet = job.active_packet
        target_url = (
            f"{demo_base_url}?job_id={job.pk}"
            if demo_base_url
            else _resolve_direct_apply_url(job, job.effective_apply_url)
        )
        attempt = ApplicationAttempt.objects.create(
            job=job,
            packet=packet,
            mode=mode,
            status="pending",
            target_url=target_url[:600],
        )
        prepared.append((attempt, job, packet, target_url))

    shot_dir = Path(settings.SCREENSHOTS_DIR)
    shot_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[ApplicationAttempt, Job, dict[str, Any]]] = []
    submitted_ids: set[int] = set()

    with sync_playwright() as p:
        context, browser = _open_browser_context(p, headed=headed)

        for idx, (attempt, job, packet, target_url) in enumerate(prepared):
            page = context.pages[0] if (idx == 0 and context.pages) else context.new_page()
            shot_path = shot_dir / f"attempt_{attempt.pk}.png"
            res = _prefill_single_page(page, job, packet, profile, target_url, shot_path)
            results.append((attempt, job, res))
            if headed:
                print(f"  Tab {idx + 1}: [#{job.pk}] {job.company} — {job.title} ({res['status']}, {len(res['filled'])} filled, {len(res['missing'])} empty)")

        if headed and interactive_wait:
            print("\n" + "=" * 68)
            print(f"JobPilot opened {len(prepared)} pre-filled tab(s) and paused BEFORE Submit.")
            print("Review each tab, complete any CAPTCHAs/remaining questions, and submit manually.")
            raw = input("Enter submitted job IDs comma-separated, 'all', or 'skip': ").strip().lower()
            if raw == "all":
                submitted_ids = {j.pk for _, j, _ in results}
            elif raw and raw != "skip":
                for tok in re.split(r"[\s,]+", raw):
                    if tok.isdigit():
                        submitted_ids.add(int(tok))
        elif headed and wait_for_close:
            _wait_for_browser_close(context)

        try:
            if browser is not None:
                browser.close()
            else:
                context.close()
        except Exception:
            pass

    # Persist all ORM updates strictly outside sync_playwright
    attempts_out: list[ApplicationAttempt] = []
    for attempt, job, res in results:
        is_submitted = job.pk in submitted_ids
        attempt.screenshot_path = res["screenshot"]
        attempt.filled_fields_json = res["filled"]
        attempt.missing_fields_json = res["missing"]
        attempt.status = "completed" if is_submitted else res["status"]
        attempt.notes = res["notes"]
        attempt.save()
        attempts_out.append(attempt)

        edu_note = (res.get("education_blocker") or "").strip()
        if edu_note and edu_note not in (job.notes or ""):
            existing_notes = (job.notes or "").strip()
            job.notes = f"{existing_notes}\n{edu_note}".strip() if existing_notes else edu_note
            job.save(update_fields=["notes"])

        if is_submitted:
            job.status = "applied"
            job.applied_at = timezone.now()
            job.save(update_fields=["status", "applied_at"])

    return attempts_out


def launch_headed_prefill_subprocess(job_id: int | None = None, *, session_id: int | None = None) -> int:
    """Spawn a detached local Playwright headed pre-fill process so the web UI returns immediately."""
    manage_py = Path(settings.BASE_DIR) / "manage.py"
    log_path = Path(settings.DATA_DIR) / "browser_launch.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    if session_id:
        cmd = [sys.executable, str(manage_py), "apply_batch", "--session-id", str(session_id), "--headed", "--wait-close"]
    elif job_id:
        cmd = [sys.executable, str(manage_py), "apply_job", str(job_id), "--headed", "--wait-close"]
    else:
        raise ValueError("Provide job_id or session_id.")

    log_file = open(log_path, "ab")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(settings.BASE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
        )
    finally:
        log_file.close()
    return proc.pid
