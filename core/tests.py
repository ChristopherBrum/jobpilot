"""Unit and integration tests for JobPilot scoring, tailoring, PDF generation, and views."""
from __future__ import annotations

from pathlib import Path

from django.test import Client, TestCase
from django.urls import reverse

from core.models import CandidateProfile, Job
from core.services.importer import import_manual_job
from core.services.scoring import (
    classify_location,
    is_software_engineering_role,
    parse_salary,
    score_job_against_profile,
)
from core.services.tailoring import generate_tailored_packet


class ScoringTests(TestCase):
    def setUp(self) -> None:
        self.profile = CandidateProfile.objects.create(
            full_name="Jordan Test",
            email="jordan@example.com",
            location="Portland, OR",
            min_salary=140000,
            years_experience=3.0,
            skills_json={
                "Languages": ["Ruby", "Python", "SQL", "JavaScript"],
                "Frameworks": ["Ruby on Rails", "Django", "React", "Hotwire / Turbo", "Node.js"],
                "Data & Cloud": ["PostgreSQL", "AWS"],
            },
            target_stacks=["Ruby on Rails", "Python", "Django", "React", "PostgreSQL", "AWS"],
            is_placeholder=True,
        )

    def test_role_relevance_filter(self) -> None:
        self.assertTrue(is_software_engineering_role("Software Engineer, Backend (Rails)"))
        self.assertTrue(is_software_engineering_role("Full-Stack Engineer - Python/Django"))
        self.assertTrue(is_software_engineering_role("Product Engineer"))
        self.assertFalse(is_software_engineering_role("Senior Account Executive"))
        self.assertFalse(is_software_engineering_role("Engineering Manager"))
        self.assertFalse(is_software_engineering_role("Software Engineering Intern"))

    def test_salary_parsing(self) -> None:
        s1 = parse_salary("Compensation: $150,000 - $185,000 plus equity.")
        self.assertEqual(s1["min"], 150000)
        self.assertEqual(s1["max"], 185000)

        s2 = parse_salary("Base range is $120k–$145k USD.")
        self.assertEqual(s2["min"], 120000)
        self.assertEqual(s2["max"], 145000)

        # Ignore non-salary funding text
        s3 = parse_salary("We raised $50M-$80M Series B.")
        self.assertIsNone(s3["min"])

    def test_location_classification(self) -> None:
        from core.services.scoring import is_us_eligible

        self.assertEqual(classify_location("Remote - US"), ("remote", "remote"))
        self.assertEqual(classify_location("Portland, OR (Hybrid)"), ("hybrid", "portland"))
        self.assertEqual(classify_location("San Francisco, CA"), ("onsite", "sf_bay"))
        self.assertEqual(classify_location("Remote - Germany only"), ("remote", "other"))
        # Regression: English word "or" must not match Oregon / Portland
        self.assertEqual(classify_location("NYC OR REMOTE"), ("remote", "remote"))
        self.assertEqual(classify_location("San Francisco Bay Area or Remote (U.S.)"), ("remote", "remote"))
        self.assertEqual(classify_location("Canada - Remote (ON, AB, BC, or NS Only)"), ("remote", "other"))

        # Strict US eligibility checks
        self.assertTrue(is_us_eligible("Remote - US"))
        self.assertTrue(is_us_eligible("Remote, Canada; Remote, United States"))
        self.assertTrue(is_us_eligible("Remote, Global"))
        self.assertTrue(is_us_eligible("Denver, CO - Hybrid"))
        self.assertFalse(is_us_eligible("Remote - European Union"))
        self.assertFalse(is_us_eligible("Remote - Ireland"))
        self.assertFalse(is_us_eligible("United Kingdom · Remote"))
        self.assertFalse(is_us_eligible("Canada - Remote (ON, AB, BC, or NS Only)"))
        self.assertFalse(is_us_eligible("Brazil"))
        self.assertFalse(is_us_eligible("ONSITE, £40k–£60k"))

    def test_score_rewards_rails_remote_and_above_floor(self) -> None:
        strong = score_job_against_profile(
            {
                "title": "Software Engineer — Ruby on Rails",
                "location": "Remote (US)",
                "salary_min": 150000,
                "salary_max": 180000,
                "description_text": "Build Ruby on Rails, PostgreSQL, React, Hotwire/Turbo, and AWS APIs.",
            },
            self.profile,
        )
        weak = score_job_against_profile(
            {
                "title": "Staff Software Engineer",
                "location": "Miami, FL",
                "salary_min": 100000,
                "salary_max": 125000,
                "description_text": "Maintain legacy Java and Azure services.",
            },
            self.profile,
        )
        self.assertTrue(strong["meets_salary_floor"])
        self.assertFalse(weak["meets_salary_floor"])
        self.assertGreater(strong["fit_score"], weak["fit_score"] + 40)


class WorkflowAndViewsTests(TestCase):
    def setUp(self) -> None:
        self.profile = CandidateProfile.objects.create(
            full_name="Jordan Test",
            email="jordan@example.com",
            phone="503-555-0100",
            location="Portland, OR",
            linkedin_url="https://linkedin.com/in/jordan-test",
            github_url="https://github.com/jordan-test",
            min_salary=140000,
            years_experience=3.0,
            summary="Backend-leaning full-stack engineer with Ruby on Rails, PostgreSQL, React, and AWS.",
            skills_json={"Languages": ["Ruby", "Python"], "Frameworks": ["Ruby on Rails", "Django", "React"], "Cloud": ["AWS", "PostgreSQL"]},
            experience_json=[
                {
                    "title": "Software Engineer",
                    "company": "TestCo",
                    "location": "Remote",
                    "dates": "2023-2026",
                    "bullets": ["Shipped Ruby on Rails APIs and PostgreSQL migrations on AWS."],
                }
            ],
            projects_json=[
                {"name": "Django Tracker", "tech": "Python, Django", "description": "Building a Django app."}
            ],
            certifications_json=["AWS Certified Cloud Practitioner"],
            education_json=[{"degree": "BS CS", "school": "State U", "dates": "2021"}],
            is_placeholder=False,
        )
        self.job, _, _ = import_manual_job(
            title="Full-Stack Software Engineer (Rails / Python)",
            company="Spruce Labs",
            location="Remote (US)",
            salary_text="$150,000 - $175,000",
            description_text=(
                "Looking for a mid-level Software Engineer with Ruby on Rails, PostgreSQL, "
                "Python/Django, React, REST APIs, and AWS experience. Docker and Redis are a plus."
            ),
        )
        self.client = Client()

    def test_tailoring_and_pdf_generation(self) -> None:
        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=True)
        self.assertEqual(packet.version, 1)
        self.assertGreaterEqual(packet.keyword_match_after, packet.keyword_match_before)
        self.assertTrue(Path(packet.resume_pdf_path).exists())
        self.assertTrue(Path(packet.cover_letter_pdf_path).exists())
        self.assertTrue(Path(packet.resume_pdf_path).read_bytes().startswith(b"%PDF-"))
        self.assertTrue(Path(packet.cover_letter_pdf_path).read_bytes().startswith(b"%PDF-"))

        # Check PDF preview endpoint
        resp = self.client.get(reverse("core:packet_pdf", args=[packet.pk, "resume"]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")

    def test_core_pages_render(self) -> None:
        for url in [
            reverse("core:jobs_list"),
            reverse("core:job_detail", args=[self.job.pk]),
            reverse("core:manual_import"),
            reverse("core:sources"),
            reverse("core:profile"),
            reverse("core:demo_apply"),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Failed GET {url}")

    def test_applications_tracker_page(self) -> None:
        # Initially visible in Open Roles, not in Applications
        open_resp = self.client.get(reverse("core:jobs_list"))
        self.assertContains(open_resp, "Spruce Labs")
        apps_empty = self.client.get(reverse("core:applications_list"))
        self.assertEqual(apps_empty.status_code, 200)
        self.assertNotContains(apps_empty, "Spruce Labs")

        # Marking Applied moves it out of default Open Roles and into /applications/
        upd = self.client.post(
            reverse("core:update_job_status", args=[self.job.pk]),
            {"status": "applied", "notes": "Sent referral note"},
            follow=True,
        )
        self.assertEqual(upd.status_code, 200)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, "applied")
        self.assertIsNotNone(self.job.applied_at)

        open_after = self.client.get(reverse("core:jobs_list"))
        self.assertNotContains(open_after, "Spruce Labs")
        apps_resp = self.client.get(reverse("core:applications_list"))
        self.assertContains(apps_resp, "Spruce Labs")
        self.assertContains(apps_resp, "Sent referral note")

        # Offer status works cleanly in tracker filter
        self.client.post(
            reverse("core:update_job_status", args=[self.job.pk]),
            {"status": "offer"},
        )
        offer_resp = self.client.get(reverse("core:applications_list") + "?status=offer")
        self.assertContains(offer_resp, "Spruce Labs")
        applied_resp = self.client.get(reverse("core:applications_list") + "?status=applied")
        self.assertNotContains(applied_resp, "Spruce Labs")

    def test_batch_prepare_and_mark_applied(self) -> None:
        job2, _, _ = import_manual_job(
            title="Backend Engineer — Python / Django",
            company="Cedar Tech",
            location="Portland, OR",
            salary_text="$145,000 - $170,000",
            description_text="Python, Django, PostgreSQL, REST APIs, AWS.",
        )
        resp = self.client.post(
            reverse("core:batch_action"),
            {"action": "prepare_batch", "job_ids": [self.job.pk, job2.pk]},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Batch Apply #")
        self.assertContains(resp, "Spruce Labs")
        self.assertContains(resp, "Cedar Tech")
        self.assertEqual(self.client.get(reverse("core:batches_list")).status_code, 200)
        self.assertIsNotNone(self.job.active_packet)
        self.assertIsNotNone(job2.active_packet)

    def test_posted_freshness_filter(self) -> None:
        from datetime import timedelta
        from django.utils import timezone

        stale_job, _, _ = import_manual_job(
            title="Backend Engineer — Ruby",
            company="OldCo",
            location="Remote (US)",
            salary_text="$150,000 - $175,000",
            description_text="Ruby on Rails, PostgreSQL.",
        )
        stale_job.posted_at = timezone.now() - timedelta(days=10)
        stale_job.save(update_fields=["posted_at"])

        self.job.posted_at = timezone.now() - timedelta(hours=12)
        self.job.save(update_fields=["posted_at"])

        self.assertTrue(self.job.is_fresh)
        self.assertFalse(stale_job.is_fresh)
        self.assertEqual(self.job.posted_age_label, "12h ago")
        self.assertEqual(stale_job.posted_age_label, "10d ago")

        resp = self.client.get(reverse("core:jobs_list") + "?posted=3")
        self.assertContains(resp, "Spruce Labs")
        self.assertNotContains(resp, "OldCo")

    def test_tailoring_dedupes_experience_and_uses_organic_summary(self) -> None:
        from core.services.tailoring import _dedupe_projects_against_experience, _natural_list

        self.assertEqual(_natural_list(["Ruby", "Python", "AWS"]), "Ruby, Python, and AWS")
        self.assertEqual(_natural_list(["Ruby", "AWS"]), "Ruby and AWS")

        exp = [{"company": "StreamHub (streamhub.example.dev)", "title": "Co-Creator", "bullets": []}]
        projects = [
            {"name": "StreamHub — Auto-Scaling WebSocket Infrastructure", "tech": "Node.js", "description": "dup"},
            {"name": "Python / Django App", "tech": "Django", "description": "keep"},
        ]
        deduped = _dedupe_projects_against_experience(projects, exp)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["name"], "Python / Django App")

        self.profile.experience_json = exp
        self.profile.projects_json = projects
        self.profile.save(update_fields=["experience_json", "projects_json"])

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        self.assertEqual(len(packet.tailored_projects_json), 1)
        self.assertNotIn("Strong fit for", packet.tailored_summary)
        self.assertNotIn("Spruce Labs", packet.tailored_summary)
        self.assertIn(" and ", packet.tailored_summary)

    def test_both_pdf_renderers_enforce_single_page(self) -> None:
        from core.management.commands.seed_jobpilot import MASTER_PROFILE_DATA
        from core.services.pdf_gen import _render_resume_reportlab, count_pdf_pages

        for field, val in MASTER_PROFILE_DATA.items():
            setattr(self.profile, field, val)
        self.profile.save()

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=True)
        self.assertEqual(count_pdf_pages(Path(packet.resume_pdf_path)), 1)

        rl_path = Path(packet.resume_pdf_path).with_name("reportlab_check.pdf")
        _render_resume_reportlab(packet, self.profile, rl_path)
        self.assertEqual(count_pdf_pages(rl_path), 1)
        rl_path.unlink(missing_ok=True)

    def test_clean_resume_header_and_contact_line(self) -> None:
        from core.services.pdf_gen import clean_header_title, format_contact_items
        from core.services.tailoring import _clean_title

        dirty = "Full-Stack Software Engineer · Ruby on Rails, TypeScript, Node.js, PostgreSQL, AWS"
        self.assertEqual(_clean_title(dirty), "Full-Stack Software Engineer")
        self.assertEqual(clean_header_title(dirty), "Full-Stack Software Engineer")
        self.assertEqual(_clean_title("Software Engineer | React | AWS"), "Software Engineer")
        self.assertEqual(_clean_title("Software Engineer (Python/Django)"), "Software Engineer")

        self.profile.headline = dirty
        self.profile.save(update_fields=["headline"])
        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        self.assertEqual(packet.tailored_headline, "Full-Stack Software Engineer")
        for forbidden in ("·", "|", "Rails", "PostgreSQL", "AWS", "React", "TypeScript"):
            self.assertNotIn(forbidden, packet.tailored_headline)

        items = format_contact_items(self.profile)
        self.assertIn("linkedin.com/in/jordan-test", items)
        self.assertIn("github.com/jordan-test", items)
        self.assertFalse(any(i.startswith("http") for i in items))

    def test_cert_items_and_subtitles_and_prose_cleanup(self) -> None:
        from core.services.pdf_gen import _parse_cert_items

        self.profile.certifications_json = ["AWS Certified Cloud Practitioner (2024)"]
        self.profile.experience_json = [
            {
                "title": "Software Engineer II",
                "company": "Acme Corp",
                "subtitle": "Backend engineer on a web platform team",
                "location": "",
                "dates": "Jan 2024 – Present",
                "bullets": ["Built APIs and search features."],
            }
        ]
        self.profile.projects_json = [
            {"name": "Analytics CLI", "tech": "Python, Django", "description": "Metrics toolkit."}
        ]
        self.profile.ai_workflow = "Run parallel coding agents with line-by-line review."
        self.profile.summary = ""
        self.profile.save()

        certs = _parse_cert_items(self.profile)
        self.assertEqual(certs, [{"name": "AWS Certified Cloud Practitioner", "year": "2024"}])

        self.job.matched_keywords_json = ["PostgreSQL", "React", "TypeScript", "Node.js", "AI / LLMs"]
        self.job.missing_keywords_json = []
        self.job.save(update_fields=["matched_keywords_json", "missing_keywords_json"])

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        self.assertNotIn("AI / LLMs", packet.tailored_summary)
        self.assertNotIn("AI / LLMs", packet.cover_letter_text)
        self.assertIn("and AI.", packet.tailored_summary)

    def test_clickable_linkedin_and_github_pdf_links(self) -> None:
        import re
        from core.services.pdf_gen import (
            _render_cover_letter_reportlab,
            _render_resume_reportlab,
            format_contact_entries,
        )

        self.profile.linkedin_url = "linkedin.com/in/jordan-test"
        self.profile.github_url = "https://github.com/jordan-test/"
        self.profile.portfolio_url = "example.dev"
        self.profile.save(update_fields=["linkedin_url", "github_url", "portfolio_url"])

        entries = format_contact_entries(self.profile)
        labels = [e["label"] for e in entries]
        self.assertEqual(labels.index("example.dev") + 1, labels.index(self.profile.location))
        by_label = {e["label"]: e["href"] for e in entries}
        self.assertEqual(by_label["linkedin.com/in/jordan-test"], "https://linkedin.com/in/jordan-test")
        self.assertEqual(by_label["github.com/jordan-test"], "https://github.com/jordan-test/")
        self.assertEqual(by_label["example.dev"], "https://example.dev")

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=True)
        rl_res = Path(packet.resume_pdf_path).with_name("rl_link_check.pdf")
        rl_cov = Path(packet.cover_letter_pdf_path).with_name("rl_cl_link_check.pdf")
        _render_resume_reportlab(packet, self.profile, rl_res)
        _render_cover_letter_reportlab(packet, self.profile, rl_cov)

        for pdf_path in (Path(packet.resume_pdf_path), rl_res):
            uris = [u.decode("utf-8", "ignore").rstrip("/") for u in re.findall(rb"/URI\s*\(([^)]+)\)", pdf_path.read_bytes())]
            self.assertIn("https://linkedin.com/in/jordan-test", uris)
            self.assertIn("https://github.com/jordan-test", uris)
            self.assertIn("https://example.dev", uris)

        # Cover letters intentionally omit the header/contact bar, date, and Re: line
        for cl_path in (Path(packet.cover_letter_pdf_path), rl_cov):
            cl_uris = [u.decode("utf-8", "ignore") for u in re.findall(rb"/URI\s*\(([^)]+)\)", cl_path.read_bytes())]
            self.assertEqual(cl_uris, [])

        rl_res.unlink(missing_ok=True)
        rl_cov.unlink(missing_ok=True)

    def test_cover_letter_casual_tone_and_personal_hooks(self) -> None:
        from django.template.loader import render_to_string
        from core.services.tailoring import _detect_personal_hook

        self.profile.personal_hooks_json = [
            {
                "domain": "trades",
                "pattern": r"\b(?:construction|general contractors?|remodeling)\b",
                "hook": "Before software engineering, I spent years in construction, so building tools for the trades hits close to home.",
            },
            {
                "domain": "automotive",
                "pattern": r"\b(?:automotive|auto repair|dealerships?|fleet management)\b",
                "hook": "I grew up around repair shops, so automotive software is close to home.",
            },
            {
                "domain": "health",
                "pattern": r"\b(?:healthcare|telehealth|clinicians?|patients?)\b",
                "hook": "I have family in healthcare and care about dependable health software.",
            },
        ]
        self.profile.save(update_fields=["personal_hooks_json"])

        # Health company triggers configured health hook
        self.job.company = "CareFlow Health"
        self.job.title = "Software Engineer"
        self.job.description_text = "We build telehealth software connecting patients and clinicians."
        self.job.save()
        domain, hook = _detect_personal_hook(self.job, self.profile)
        self.assertEqual(domain, "health")
        self.assertIn("family in healthcare", hook)
        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        self.assertIn("Hi CareFlow Health team,", packet.cover_letter_text)
        self.assertIn("family in healthcare", packet.cover_letter_text)
        self.assertLess(len(packet.cover_letter_text.split()), 165)

        # Rendered cover letter template omits header, date, and Re:
        cl_html = render_to_string("core/cover_letter_pdf.html", {
            "packet": packet,
            "profile": self.profile,
            "job": self.job,
            "cover_paragraphs": [p.strip() for p in packet.cover_letter_text.split("\n\n") if p.strip()],
        })
        self.assertNotIn("<header", cl_html)
        self.assertNotIn("Re:", cl_html)
        self.assertNotIn(self.profile.email, cl_html)

        # Automotive triggers configured automotive hook
        self.job.company = "TorqueOS"
        self.job.description_text = "Software for automotive repair shops, dealerships, and fleet management."
        self.job.save()
        domain, hook = _detect_personal_hook(self.job, self.profile)
        self.assertEqual(domain, "automotive")
        self.assertIn("repair shops", hook)

        # Trades / construction triggers configured trades hook
        self.job.company = "JobSite Pro"
        self.job.description_text = "Building workflow tools for commercial construction and general contractors."
        self.job.save()
        domain, hook = _detect_personal_hook(self.job, self.profile)
        self.assertEqual(domain, "trades")
        self.assertIn("construction", hook)

        # Benefits boilerplate must NOT trigger false hooks
        self.job.company = "LedgerGrid"
        self.job.description_text = (
            "Fintech ledger API with automated reconciliation and auto-scaling infrastructure.\n"
            "Benefits:\n- Full health insurance, dental, vision, and mental health days."
        )
        self.job.save()
        domain, hook = _detect_personal_hook(self.job, self.profile)
        self.assertIsNone(domain)
        self.assertEqual(hook, "")

    def test_no_em_dashes_in_generated_text(self) -> None:
        import json
        from core.management.commands.seed_jobpilot import MASTER_PROFILE_DATA
        from core.services.tailoring import _strip_em_dashes

        self.assertEqual(_strip_em_dashes("hello — world"), "hello, world")
        self.assertEqual(_strip_em_dashes("Done — really."), "Done, really.")
        self.assertEqual(_strip_em_dashes("Wait. — Really"), "Wait. Really")

        for field, val in MASTER_PROFILE_DATA.items():
            setattr(self.profile, field, val)
        self.profile.save()

        self.job.company = "TorqueOS"
        self.job.description_text = "Software for automotive repair shops and fleet management."
        self.job.save()

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        for blob in (
            packet.tailored_headline,
            packet.tailored_summary,
            packet.cover_letter_text,
            json.dumps(packet.tailored_experience_json),
            json.dumps(packet.tailored_projects_json),
            json.dumps(packet.form_answers_json),
        ):
            self.assertNotIn("—", blob)

    def test_cover_letter_opener_priority_stack(self) -> None:
        self.profile.full_name = "Alexander Rivera"
        self.profile.work_authorization = "US citizen"
        self.profile.common_answers_json = {"preferred_first_name": "Alex"}
        self.profile.experience_json = [
            {
                "title": "Software Engineer II",
                "company": "Acme Corp",
                "dates": "2024 – Present",
                "bullets": ["Stabilized CI/CD and added deployment alerts."],
            }
        ]
        self.profile.personal_hooks_json = [
            {
                "domain": "health",
                "pattern": r"\b(?:telehealth|clinicians?|patients?)\b",
                "hook": "Healthcare software matters to my family.",
            }
        ]
        self.profile.save()

        # Priority 3: generic recent role opener + preferred first name sign-off
        self.job.company = "Notion"
        self.job.title = "Software Engineer, Trust & Safety"
        self.job.description_text = "Build backend systems for Trust & Safety and abuse prevention."
        self.job.personal_note = ""
        self.job.save()
        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        self.assertNotIn("I came across", packet.cover_letter_text)
        self.assertIn("Acme Corp", packet.cover_letter_text)
        self.assertTrue(packet.cover_letter_text.endswith("Best,\nAlex Rivera"))

        # Priority 2: configured personal hook overrides generic opener
        self.job.company = "CareFlow Health"
        self.job.description_text = "Telehealth software for patients and clinicians."
        self.job.save()
        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
        self.assertIn("Healthcare software matters to my family.", packet.cover_letter_text)
        self.assertIn("deployment alerts", packet.cover_letter_text)

        # Priority 1: manual personal_note saved via tailor_job overrides domain hooks & themes
        self.job.company = "CareFlow Health"
        self.job.description_text = "Telehealth software for patients and clinicians."
        self.job.save()
        resp = self.client.post(
            reverse("core:tailor_job", args=[self.job.pk]),
            {"personal_note": "I've used CareFlow for my own appointments and loved how clean it feels"},
        )
        self.assertEqual(resp.status_code, 302)
        self.job.refresh_from_db()
        self.assertIn("CareFlow for my own appointments", self.job.personal_note)
        latest = self.job.active_packet
        self.assertIsNotNone(latest)
        self.assertIn("I've used CareFlow for my own appointments and loved how clean it feels.", latest.cover_letter_text)
        self.assertNotIn("40 years", latest.cover_letter_text)

        work_auth_qa = next(
            q for q in latest.form_answers_json if "authorized to work" in q["question"].lower()
        )
        self.assertEqual(work_auth_qa["answer"], "US citizen. No sponsorship required.")

        # Compensation expectations: range up to posted max, or '<floor>+' when no range is posted
        self.profile.min_salary = 140000
        self.profile.save(update_fields=["min_salary"])
        comp_cases = (
            (None, None, "$140,000+"),
            (125000, 180000, "$140,000 - $180,000"),
            (165000, 210000, "$165,000 - $210,000"),
            (None, 185000, "$140,000 - $185,000"),
            (170000, None, "$170,000+"),
            (100000, 120000, "$140,000+"),
            (140000, 140000, "$140,000"),
        )
        for salary_min, salary_max, expected in comp_cases:
            self.job.salary_min = salary_min
            self.job.salary_max = salary_max
            self.job.save(update_fields=["salary_min", "salary_max"])
            pkt = generate_tailored_packet(self.job, self.profile, render_pdfs=False)
            comp_qa = next(
                q for q in pkt.form_answers_json if "compensation" in q["question"].lower()
            )
            self.assertEqual(comp_qa["answer"], expected)

    def test_greenhouse_v2_widgets_and_self_improving_rules(self) -> None:
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from core.services.applier import _prefill_single_page
        from core.services.pdf_gen import _resolve_chrome_executable

        self.profile.full_name = "Jordan Test"
        self.profile.common_answers_json = {
            "preferred_first_name": "Jordy",
            "country": "United States",
            "current_company": "Acme Corp",
            "previously_worked": "No",
            "non_compete": "",
            "custom_rules": {},
        }
        self.profile.save(update_fields=["full_name", "common_answers_json"])

        # Save a custom rule via the self-improving endpoint
        resp = self.client.post(
            reverse("core:save_common_answer"),
            {"question_label": "What is your GitLab username?*", "answer_value": "JordanTestDev"},
        )
        self.assertEqual(resp.status_code, 302)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.common_answers_json["custom_rules"]["What is your GitLab username?"], "JordanTestDev")

        mock_html = """<!DOCTYPE html>
<html><body>
<div class="field"><label for="first_name">First Name *</label><input id="first_name" type="text"></div>
<div class="field"><label for="last_name">Last Name *</label><input id="last_name" type="text"></div>
<div class="field"><label for="pref">Preferred First Name *</label><input id="pref" type="text"></div>
<div class="field"><label for="email">Email *</label><input id="email" type="email"></div>
<div class="field">
  <label for="country_code">Country *</label>
  <div class="select__control"><span class="select__single-value"></span><input id="country_code" role="combobox" aria-haspopup="listbox"></div>
  <div class="menu" style="display:none">
    <div role="option" class="select__option">Canada +1</div>
    <div role="option" class="select__option">United States Minor Outlying Islands +1</div>
    <div role="option" class="select__option">United States +1</div>
  </div>
</div>
<div class="field"><label for="phone">Phone *</label><input id="phone" type="tel"></div>
<div class="field"><label for="curr_co">Current Company *</label><input id="curr_co" type="text"></div>
<div class="field">
  <label for="agree">Are you subject to any employment agreements and/or post-employment restrictions with your current employer or a past employer? *</label>
  <div class="select__control"><span class="select__single-value"></span><input id="agree" role="combobox" aria-haspopup="listbox"></div>
  <div class="menu" style="display:none">
    <div role="option" class="select__option">Yes</div>
    <div role="option" class="select__option">No</div>
  </div>
</div>
<div class="field">
  <label for="sponsor">Will you now or in the future require sponsorship for a visa to remain in your current location? *</label>
  <select id="sponsor"><option value="">Select...</option><option value="yes">Yes</option><option value="no">No</option></select>
</div>
<div class="field">
  <label for="prev">Have you previously worked at or consulted for GitLab? *</label>
  <select id="prev"><option value="">Select...</option><option value="yes">Yes</option><option value="no">No</option></select>
</div>
<div class="field">
  <label for="living">This role is open to candidates located in Canada or the US. Are you currently living in, and planning to work from, one of these countries? *</label>
  <select id="living"><option value="">Select...</option><option value="yes">Yes</option><option value="no">No</option></select>
</div>
<div class="field">
  <label for="res_country">What is your current country of residence? *</label>
  <select id="res_country"><option value="">Select...</option><option value="CA">Canada</option><option value="UM">United States Minor Outlying Islands</option><option value="US">United States</option></select>
</div>
<div class="field">
  <label for="gl_user">What is your GitLab username?</label>
  <input id="gl_user" type="text">
</div>
<script>
window._agreeClicked = false;
document.getElementById('agree').addEventListener('click', () => { window._agreeClicked = true; });
document.querySelectorAll('input[role="combobox"]').forEach(cb => {
  const field = cb.closest('.field');
  const menu = field.querySelector('.menu');
  const sv = field.querySelector('.select__single-value');
  cb.addEventListener('click', () => { menu.style.display = 'block'; });
  menu.querySelectorAll('[role="option"]').forEach(opt => {
    opt.addEventListener('click', () => {
      sv.textContent = opt.textContent;
      cb.value = '';
      menu.style.display = 'none';
    });
  });
});
</script>
</body></html>"""

        shot_path = Path("/tmp/test_gh_shot.png")
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = _resolve_chrome_executable()
            if exe:
                kwargs["executable_path"] = exe
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(mock_html, wait_until="load")
            with patch.object(page, "goto", return_value=None):
                res = _prefill_single_page(page, self.job, None, self.profile, "about:blank", shot_path)
            self.assertEqual(page.locator("#pref").input_value(), "Jordy")
            self.assertEqual(page.locator("#country_code").locator("xpath=ancestor::div[contains(@class,'select__control')]").locator(".select__single-value").inner_text().strip(), "United States +1")
            self.assertEqual(page.locator("#curr_co").input_value(), "Acme Corp")
            self.assertEqual(page.locator("#sponsor").input_value(), "no")
            self.assertEqual(page.locator("#prev").input_value(), "no")
            self.assertEqual(page.locator("#living").input_value(), "yes")
            self.assertEqual(page.locator("#res_country").input_value(), "US")
            self.assertEqual(page.locator("#gl_user").input_value(), "JordanTestDev")
            # Legal employment-agreement combobox mentioning "current employer" must NEVER be clicked or filled
            self.assertFalse(page.evaluate("() => window._agreeClicked"))
            self.assertEqual(page.locator("#agree").locator("xpath=ancestor::div[contains(@class,'select__control')]").locator(".select__single-value").inner_text().strip(), "")
            browser.close()

        shot_path.unlink(missing_ok=True)
        self.assertEqual(res["status"], "prefilled_paused")
        self.assertTrue(any("employment agreements" in m.lower() for m in res["missing"]))

    def test_one_click_launch_endpoints(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.models import BatchApplySession

        mock_proc = MagicMock(pid=4242)
        with patch("core.services.applier.subprocess.Popen", return_value=mock_proc) as popen:
            resp = self.client.post(reverse("core:launch_browser_apply", args=[self.job.pk]))
            self.assertEqual(resp.status_code, 302)
            cmd = popen.call_args[0][0]
            self.assertIn("apply_job", cmd)
            self.assertIn("--headed", cmd)
            self.assertIn("--wait-close", cmd)

            batch = BatchApplySession.objects.create(status="ready")
            batch.jobs.add(self.job)
            resp2 = self.client.post(reverse("core:batch_launch_browser_apply", args=[batch.pk]))
            self.assertEqual(resp2.status_code, 302)
            cmd2 = popen.call_args[0][0]
            self.assertIn("apply_batch", cmd2)
            self.assertIn("--wait-close", cmd2)

    def test_batch_save_common_answers_hides_saved_fields(self) -> None:
        from core.models import ApplicationAttempt

        attempt = ApplicationAttempt.objects.create(
            job=self.job,
            mode="headed",
            status="prefilled_paused",
            missing_fields_json=[
                "What is your GitLab username?",
                "How would you rate your Python experience? *",
                "Any interview accommodations?",
            ],
        )
        # Save two answers together and leave one blank
        resp = self.client.post(
            reverse("core:save_common_answer"),
            {
                "question_label": [
                    "What is your GitLab username?",
                    "How would you rate your Python experience? *",
                    "Any interview accommodations?",
                ],
                "answer_value": [
                    "JordanTestDev",
                    "4",
                    "",
                ],
                "next": reverse("core:job_detail", args=[self.job.pk]),
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.profile.refresh_from_db()
        rules = self.profile.common_answers_json["custom_rules"]
        self.assertEqual(rules["What is your GitLab username?"], "JordanTestDev")
        self.assertEqual(rules["How would you rate your Python experience?"], "4")
        self.assertNotIn("Any interview accommodations?", rules)

        detail = self.client.get(reverse("core:job_detail", args=[self.job.pk]))
        self.assertContains(detail, "Still needs your input (1)")
        self.assertContains(detail, "Saved rule:")
        self.assertContains(detail, "JordanTestDev")
        self.assertContains(detail, "Any interview accommodations?")
        self.assertEqual(attempt.missing_fields_json, [
            "What is your GitLab username?",
            "How would you rate your Python experience? *",
            "Any interview accommodations?",
        ])

    def test_eeo_race_fallback_and_hispanic_guard(self) -> None:
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from core.services.applier import _expand_choice_candidates, _prefill_single_page
        from core.services.pdf_gen import _resolve_chrome_executable

        self.assertEqual(_expand_choice_candidates("White, European"), ["White, European", "White", "European"])
        self.assertEqual(_expand_choice_candidates("white or european"), ["white or european", "white", "european"])

        self.profile.common_answers_json = {"country": "United States", "eeo_ethnicity": "White, European"}
        self.profile.save(update_fields=["common_answers_json"])

        mock_html = """<!DOCTYPE html>
<html><body>
<div class="field">
  <label for="hisp">Are you Hispanic/Latino?</label>
  <select id="hisp"><option value="">Select...</option><option value="yes">Yes</option><option value="no">No</option></select>
</div>
<div class="field">
  <label for="race">Please identify your race</label>
  <div class="select__control"><span class="select__single-value"></span><input id="race" role="combobox" aria-haspopup="listbox"></div>
  <div class="menu" style="display:none">
    <div role="option" class="select__option">Asian</div>
    <div role="option" class="select__option">European</div>
    <div role="option" class="select__option">Decline to self-identify</div>
  </div>
</div>
<script>
document.querySelectorAll('input[role="combobox"]').forEach(cb => {
  const field = cb.closest('.field');
  const menu = field.querySelector('.menu');
  const sv = field.querySelector('.select__single-value');
  cb.addEventListener('click', () => { menu.style.display = 'block'; });
  menu.querySelectorAll('[role="option"]').forEach(opt => {
    opt.addEventListener('click', () => {
      sv.textContent = opt.textContent;
      cb.value = '';
      menu.style.display = 'none';
    });
  });
});
</script>
</body></html>"""

        shot_path = Path("/tmp/test_race_shot.png")
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = _resolve_chrome_executable()
            if exe:
                kwargs["executable_path"] = exe
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(mock_html, wait_until="load")
            with patch.object(page, "goto", return_value=None):
                _prefill_single_page(page, self.job, None, self.profile, "about:blank", shot_path)
            self.assertEqual(page.locator("#hisp").input_value(), "")
            self.assertEqual(
                page.locator("#race").locator("xpath=ancestor::div[contains(@class,'select__control')]").locator(".select__single-value").inner_text().strip(),
                "European",
            )
            browser.close()
        shot_path.unlink(missing_ok=True)

    def test_pdf_filename_convention(self) -> None:
        from types import SimpleNamespace
        from core.services.pdf_gen import build_packet_filenames

        self.profile.full_name = "Jordan Test"
        self.profile.save(update_fields=["full_name"])

        r1, c1 = build_packet_filenames(self.profile, SimpleNamespace(company="Accruent", title="Software Engineer II"))
        self.assertEqual(r1, "Jordan Test Resume - Accruent Software Engineer II.pdf")
        self.assertEqual(c1, "Jordan Test Cover Letter - Accruent Software Engineer II.pdf")

        r2, c2 = build_packet_filenames(self.profile, SimpleNamespace(company="11x", title="Software Engineer, Agents"))
        self.assertEqual(r2, "Jordan Test Resume - 11x Software Engineer Agents.pdf")
        self.assertEqual(c2, "Jordan Test Cover Letter - 11x Software Engineer Agents.pdf")

        r3, _ = build_packet_filenames(self.profile, SimpleNamespace(company="Notion", title="Software Engineer, Trust & Safety / API"))
        self.assertEqual(r3, "Jordan Test Resume - Notion Software Engineer Trust Safety API.pdf")

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=True)
        expected_r, expected_c = build_packet_filenames(self.profile, self.job)
        self.assertEqual(Path(packet.resume_pdf_path).name, expected_r)
        self.assertEqual(Path(packet.cover_letter_pdf_path).name, expected_c)
        self.assertTrue(Path(packet.resume_pdf_path).exists())
        self.assertTrue(Path(packet.cover_letter_pdf_path).exists())

    def test_apply_now_cta_spa_and_iframe(self) -> None:
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from core.services.applier import _prefill_single_page
        from core.services.pdf_gen import _resolve_chrome_executable

        self.profile.full_name = "Jordan Test"
        self.profile.email = "jordan.test@example.com"
        self.profile.common_answers_json = {
            "preferred_first_name": "Jordy",
            "country": "United States",
        }
        self.profile.save(update_fields=["full_name", "email", "common_answers_json"])

        spa_html = """<!DOCTYPE html>
<html><body>
  <a id="decoy-index" href="/careers/positions">Open positions</a>
  <a id="decoy-index-apply" href="/careers/positions">Apply</a>
  <button id="decoy-filter" type="button">Apply filter</button>
  <button id="decoy-applied" type="button">Applied</button>
  <button id="apply-now" type="button">Apply now</button>
  <form id="newsletter" class="newsletter-form">
    <input id="newsletter-email" type="email" placeholder="Newsletter email">
  </form>
  <div id="app-mount"></div>
  <script>
    window._decoyClicked = false;
    window._applyClicked = false;
    document.getElementById('decoy-index').addEventListener('click', (e) => { e.preventDefault(); window._decoyClicked = true; });
    document.getElementById('decoy-index-apply').addEventListener('click', (e) => { e.preventDefault(); window._decoyClicked = true; });
    document.getElementById('decoy-filter').addEventListener('click', () => { window._decoyClicked = true; });
    document.getElementById('decoy-applied').addEventListener('click', () => { window._decoyClicked = true; });
    document.getElementById('apply-now').addEventListener('click', () => {
      window._applyClicked = true;
      setTimeout(() => {
        document.getElementById('app-mount').innerHTML = `
          <div class="field"><label for="first_name">First Name *</label><input id="first_name" type="text"></div>
          <div class="field"><label for="last_name">Last Name *</label><input id="last_name" type="text"></div>
          <div class="field"><label for="pref">Preferred First Name *</label><input id="pref" type="text"></div>
          <div class="field"><label for="email">Email *</label><input id="email" type="email"></div>
        `;
      }, 250);
    });
  </script>
</body></html>"""

        iframe_html = r"""<!DOCTYPE html>
<html><body>
  <button id="apply-now-frame" type="button">Apply Now</button>
  <div id="frame-mount"></div>
  <script>
    const frameDoc = `<!DOCTYPE html><html><body>
      <div class="field"><label for="first_name">First Name *</label><input id="first_name" type="text"></div>
      <div class="field"><label for="email">Email *</label><input id="email" type="email"></div>
      <div class="field">
        <label for="country_code">Country *</label>
        <div class="select__control"><span class="select__single-value"></span><input id="country_code" role="combobox" aria-haspopup="listbox"></div>
        <div class="menu" style="display:none">
          <div role="option" class="select__option">Canada +1</div>
          <div role="option" class="select__option">United States +1</div>
        </div>
      </div>
      <script>
        document.querySelectorAll('input[role="combobox"]').forEach(cb => {
          const field = cb.closest('.field');
          const menu = field.querySelector('.menu');
          const sv = field.querySelector('.select__single-value');
          cb.addEventListener('click', () => { menu.style.display = 'block'; });
          menu.querySelectorAll('[role="option"]').forEach(opt => {
            opt.addEventListener('click', () => {
              sv.textContent = opt.textContent;
              cb.value = '';
              menu.style.display = 'none';
            });
          });
        });
      <\/script>
    </body></html>`;
    document.getElementById('apply-now-frame').addEventListener('click', () => {
      setTimeout(() => {
        const f = document.createElement('iframe');
        f.id = 'gh_embed';
        f.style.width = '800px';
        f.style.height = '600px';
        f.srcdoc = frameDoc;
        document.getElementById('frame-mount').appendChild(f);
      }, 200);
    });
  </script>
</body></html>"""

        shot1 = Path("/tmp/test_apply_spa.png")
        shot2 = Path("/tmp/test_apply_iframe.png")
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = _resolve_chrome_executable()
            if exe:
                kwargs["executable_path"] = exe
            browser = p.chromium.launch(**kwargs)

            # 1. SPA page: ignore decoys + newsletter email, click "Apply now", fill delayed fields
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(spa_html, wait_until="load")
            with patch.object(page, "goto", return_value=None):
                res1 = _prefill_single_page(page, self.job, None, self.profile, "about:blank", shot1)
            self.assertFalse(page.evaluate("() => window._decoyClicked"))
            self.assertTrue(page.evaluate("() => window._applyClicked"))
            self.assertEqual(page.locator("#newsletter-email").input_value(), "")
            self.assertEqual(page.locator("#first_name").input_value(), "Jordan")
            self.assertEqual(page.locator("#last_name").input_value(), "Test")
            self.assertEqual(page.locator("#pref").input_value(), "Jordy")
            self.assertEqual(page.locator("#email").input_value(), "jordan.test@example.com")
            self.assertEqual(res1["status"], "prefilled_paused")

            # 2. Embedded iframe mounted after clicking "Apply Now", including React-Select combobox
            page2 = browser.new_page(viewport={"width": 1280, "height": 900})
            page2.set_content(iframe_html, wait_until="load")
            with patch.object(page2, "goto", return_value=None):
                res2 = _prefill_single_page(page2, self.job, None, self.profile, "about:blank", shot2)
            fl = page2.frame_locator("#gh_embed")
            self.assertEqual(fl.locator("#first_name").input_value(), "Jordan")
            self.assertEqual(fl.locator("#email").input_value(), "jordan.test@example.com")
            self.assertEqual(
                fl.locator("#country_code").locator("xpath=ancestor::div[contains(@class,'select__control')]").locator(".select__single-value").inner_text().strip(),
                "United States +1",
            )
            self.assertEqual(res2["status"], "prefilled_paused")
            browser.close()

        shot1.unlink(missing_ok=True)
        shot2.unlink(missing_ok=True)

    def test_resolve_direct_greenhouse_apply_url(self) -> None:
        from types import SimpleNamespace
        from core.services.applier import _resolve_direct_apply_url

        gh_src = SimpleNamespace(source_type="greenhouse", identifier="coinbase")
        coinbase_job = SimpleNamespace(source=gh_src, ats_type="greenhouse", external_id="8164730")
        self.assertEqual(
            _resolve_direct_apply_url(coinbase_job, "https://www.coinbase.com/careers/positions/8164730?gh_jid=8164730"),
            "https://job-boards.greenhouse.io/embed/job_app?for=coinbase&token=8164730",
        )

        stripe_job = SimpleNamespace(
            source=SimpleNamespace(source_type="greenhouse", identifier="stripe"),
            ats_type="greenhouse",
            external_id="6042172",
        )
        self.assertEqual(
            _resolve_direct_apply_url(stripe_job, "https://stripe.com/jobs/search?gh_jid=6042172"),
            "https://job-boards.greenhouse.io/embed/job_app?for=stripe&token=6042172",
        )

        # Already on greenhouse.io, localhost, about:blank, or non-greenhouse source -> leave untouched
        direct = "https://job-boards.greenhouse.io/gitlab/jobs/8973357002"
        self.assertEqual(_resolve_direct_apply_url(coinbase_job, direct), direct)
        self.assertEqual(_resolve_direct_apply_url(coinbase_job, "http://127.0.0.1:8000/demo?job_id=1"), "http://127.0.0.1:8000/demo?job_id=1")
        self.assertEqual(_resolve_direct_apply_url(coinbase_job, "about:blank"), "about:blank")
        ashby_job = SimpleNamespace(
            source=SimpleNamespace(source_type="ashby", identifier="linear"),
            ats_type="ashby",
            external_id="abc",
        )
        self.assertEqual(
            _resolve_direct_apply_url(ashby_job, "https://jobs.ashbyhq.com/linear/abc"),
            "https://jobs.ashbyhq.com/linear/abc",
        )

    def test_greenhouse_experience_location_degree_blocker_and_scoped_combobox(self) -> None:
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from core.services.applier import (
            _candidate_has_college_degree,
            _clean_company_name,
            _parse_experience_dates,
            _prefill_single_page,
        )
        from core.services.pdf_gen import _resolve_chrome_executable

        # Pure helper checks
        self.assertEqual(_clean_company_name("StreamHub (streamhub.example.dev)"), "StreamHub")
        self.assertEqual(_parse_experience_dates("Aug 2024 – Sep 2026"), ("August", "2024", "September", "2026", False))
        self.assertEqual(_parse_experience_dates("2023 – 2024"), ("", "2023", "", "2024", False))
        self.assertEqual(_parse_experience_dates("Aug 2024 – Present"), ("August", "2024", "", "", True))

        self.profile.location = "Portland, OR"
        self.profile.experience_json = [
            {"company": "Acme Corp", "title": "Software Engineer III", "dates": "Aug 2024 – Sep 2026"},
            {"company": "StreamHub (streamhub.example.dev)", "title": "Software Engineer and Co-Creator", "dates": "2023 – 2024"},
        ]
        self.profile.education_json = [
            {"degree": "Software Engineering Program (mastery-based, non-degree)", "school": "Example Academy", "dates": "2022 – 2023"}
        ]
        self.assertFalse(_candidate_has_college_degree(self.profile))

        self.profile.common_answers_json = {
            "country": "United States",
            "previously_worked": "No",
            "how_did_you_hear": "Company Careers Page",
            "eeo_veteran": "I am not a protected veteran",
            "over_18": "Yes",
            "government_official": "No",
            "conflict_of_interest": "No",
            "ai_tools_usage": "I design or automate workflows with AI tools (e.g., building agents, integrating AI into team processes).",
        }
        self.profile.save(update_fields=["location", "experience_json", "education_json", "common_answers_json"])

        mock_html = r"""<!DOCTYPE html>
<html><body>
  <!-- Hidden global intl-tel-input list that must NOT hijack React-Select menus -->
  <ul role="listbox" class="iti__country-list">
    <li role="option">Afghanistan+93</li>
    <li role="option">Albania+355</li>
  </ul>

  <div class="field select__container">
    <label for="candidate-location">Location (City)*</label>
    <div class="select__control"><span class="select__single-value"></span>
      <input id="candidate-location" role="combobox" aria-controls="lb-loc" aria-haspopup="listbox">
    </div>
    <div id="lb-loc" role="listbox" class="select__menu-list" style="display:none"></div>
  </div>

  <section id="employment-section">
    <div id="emp-rows">
      <div>
        <input id="company-name-0" type="text">
        <input id="title-0" type="text">
        <div class="select__container">
          <div class="select__control"><span class="select__single-value"></span>
            <input id="start-date-month-0" role="combobox" aria-controls="lb-sm-0">
          </div>
          <div id="lb-sm-0" role="listbox" class="select__menu-list" style="display:none">
            <div role="option" class="select__option">August</div>
            <div role="option" class="select__option">September</div>
          </div>
        </div>
        <input id="start-date-year-0" type="text">
        <div class="select__container">
          <div class="select__control"><span class="select__single-value"></span>
            <input id="end-date-month-0" role="combobox" aria-controls="lb-em-0">
          </div>
          <div id="lb-em-0" role="listbox" class="select__menu-list" style="display:none">
            <div role="option" class="select__option">August</div>
            <div role="option" class="select__option">September</div>
          </div>
        </div>
        <input id="end-date-year-0" type="text">
      </div>
    </div>
    <button id="add-emp" type="button" class="add-another-button">Add another</button>
  </section>

  <section id="education-section">
    <label for="school--0">School*</label><input id="school--0" role="combobox">
    <label for="degree--0">Degree*</label><input id="degree--0" role="combobox">
    <label for="discipline--0">Discipline*</label><input id="discipline--0" role="combobox">
    <button id="add-edu" type="button" class="add-another-button">Add another</button>
  </section>

  <div class="field select__container">
    <label for="q_18">Are you at least 18 years of age?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_18" role="combobox" aria-controls="lb-18"></div>
    <div id="lb-18" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes</div><div role="option" class="select__option">No</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_prev">Have you previously been employed by Coinbase in any capacity?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_prev" role="combobox" aria-controls="lb-prev"></div>
    <div id="lb-prev" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes</div><div role="option" class="select__option">No</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_hear">How did you hear about this job?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_hear" role="combobox" aria-controls="lb-hear"></div>
    <div id="lb-hear" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Career Page</div><div role="option" class="select__option">LinkedIn</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_priv">Please confirm receipt of the above linked Global Data Privacy Notice and US Arbitration Agreement.*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_priv" role="combobox" aria-controls="lb-priv"></div>
    <div id="lb-priv" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Confirmed</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_ai_consent">I understand that Coinbase may use AI tools to assist in the application and interview process.*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_ai_consent" role="combobox" aria-controls="lb-aic"></div>
    <div id="lb-aic" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_ai_use">Which of the following best describes how you use AI tools today?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_ai_use" role="combobox" aria-controls="lb-aiu"></div>
    <div id="lb-aiu" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">I regularly use AI tools to speed up existing tasks.</div>
      <div role="option" class="select__option">I design or automate workflows with AI tools (e.g., building agents, integrating AI into team processes).</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_gov1">Are you a current government official or were you a government official in the last five years?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_gov1" role="combobox" aria-controls="lb-gov1"></div>
    <div id="lb-gov1" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">No, I am not a current or former Government Official</div>
      <div role="option" class="select__option">Yes, I am a current Government Official</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_gov2">Are you a close relative of a government official?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_gov2" role="combobox" aria-controls="lb-gov2"></div>
    <div id="lb-gov2" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes, I am a relative of a government official.</div>
      <div role="option" class="select__option">No, I am not a relative of a government official.</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_coi">To your knowledge, do you or a close relative have a conflict of interest?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_coi" role="combobox" aria-controls="lb-coi"></div>
    <div id="lb-coi" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes</div><div role="option" class="select__option">No</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="q_ref">To your knowledge, were you referred to this position by a senior leader at an institutional client?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_ref" role="combobox" aria-controls="lb-ref"></div>
    <div id="lb-ref" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes</div><div role="option" class="select__option">No</div>
    </div>
  </div>
  <div class="field select__container">
    <label for="veteran_status">Veteran Status</label>
    <div class="select__control"><span class="select__single-value"></span><input id="veteran_status" role="combobox" aria-controls="lb-vet"></div>
    <div id="lb-vet" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">I am not a protected veteran</div>
      <div role="option" class="select__option">I don't wish to answer</div>
    </div>
  </div>

  <script>
    window._eduAddClicked = false;
    document.getElementById('add-edu').addEventListener('click', () => { window._eduAddClicked = true; });
    document.getElementById('add-emp').addEventListener('click', () => {
      const row = document.createElement('div');
      row.innerHTML = '<input id="company-name-1" type="text"><input id="title-1" type="text"><input id="start-date-year-1" type="text"><input id="end-date-year-1" type="text">';
      document.getElementById('emp-rows').appendChild(row);
    });
    function wireCombo(cb) {
      const lb = document.getElementById(cb.getAttribute('aria-controls'));
      if (!lb) return;
      const sv = cb.closest('.select__control').querySelector('.select__single-value');
      cb.addEventListener('click', () => { lb.style.display = 'block'; });
      lb.addEventListener('click', (e) => {
        const opt = e.target.closest('[role="option"]');
        if (!opt) return;
        sv.textContent = opt.textContent.trim();
        cb.value = '';
        lb.style.display = 'none';
      });
    }
    document.querySelectorAll('input[role="combobox"][aria-controls]').forEach(wireCombo);
    const locInput = document.getElementById('candidate-location');
    const locMenu = document.getElementById('lb-loc');
    locInput.addEventListener('input', () => {
      setTimeout(() => {
        locMenu.innerHTML = '<div role="option" class="select__option">North Portland, Oregon, United States</div><div role="option" class="select__option">Portland, Oregon, United States</div>';
        locMenu.style.display = 'block';
      }, 220);
    });
  </script>
</body></html>"""

        shot = Path("/tmp/test_cb_full.png")
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = _resolve_chrome_executable()
            if exe:
                kwargs["executable_path"] = exe
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(mock_html, wait_until="load")
            with patch.object(page, "goto", return_value=None):
                res = _prefill_single_page(page, self.job, None, self.profile, "about:blank", shot)

            def sv(cid: str) -> str:
                return page.locator(f"#{cid}").locator("xpath=ancestor::div[contains(@class,'select__control')]").locator(".select__single-value").inner_text().strip()

            self.assertEqual(sv("candidate-location"), "Portland, Oregon, United States")
            self.assertEqual(page.locator("#company-name-0").input_value(), "Acme Corp")
            self.assertEqual(page.locator("#title-0").input_value(), "Software Engineer III")
            self.assertEqual(sv("start-date-month-0"), "August")
            self.assertEqual(page.locator("#start-date-year-0").input_value(), "2024")
            self.assertEqual(sv("end-date-month-0"), "September")
            self.assertEqual(page.locator("#end-date-year-0").input_value(), "2026")
            self.assertEqual(page.locator("#company-name-1").input_value(), "StreamHub")
            self.assertEqual(page.locator("#title-1").input_value(), "Software Engineer and Co-Creator")
            self.assertEqual(page.locator("#start-date-year-1").input_value(), "2023")
            self.assertEqual(page.locator("#end-date-year-1").input_value(), "2024")
            self.assertFalse(page.evaluate("() => window._eduAddClicked"))
            self.assertEqual(page.locator("#school--0").input_value(), "")
            self.assertEqual(sv("q_18"), "Yes")
            self.assertEqual(sv("q_prev"), "No")
            self.assertEqual(sv("q_hear"), "Career Page")
            self.assertEqual(sv("q_priv"), "")  # left for manual review
            self.assertEqual(sv("q_ai_consent"), "")  # left for manual review
            self.assertTrue(sv("q_ai_use").startswith("I design or automate workflows"))
            self.assertTrue(sv("q_gov1").startswith("No, I am not"))
            self.assertTrue(sv("q_gov2").startswith("No, I am not"))
            self.assertEqual(sv("q_coi"), "No")
            self.assertEqual(sv("q_ref"), "No")
            self.assertEqual(sv("veteran_status"), "I am not a protected veteran")
            browser.close()

        shot.unlink(missing_ok=True)
        self.assertIn("no college degree", res["education_blocker"].lower())
        self.assertIn("Cannot apply", res["notes"])

    def test_seniority_yoe_and_domain_filtering(self) -> None:
        from core.services.scoring import extract_required_yoe, score_job_against_profile

        self.profile.years_experience = 3.0
        self.profile.save(update_fields=["years_experience"])

        self.assertEqual(extract_required_yoe("3+ years of professional software engineering experience"), 3)
        self.assertEqual(extract_required_yoe("Looking for 8+ years of hands-on React and Node, AWS serverless experience"), 8)
        self.assertEqual(extract_required_yoe("You bring 10+ years of experience building distributed databases."), 10)
        self.assertIsNone(extract_required_yoe("Founded over 10 years ago, we help teams ship faster."))
        self.assertIsNone(extract_required_yoe("Nice to have: 8+ years of Rails experience."))
        self.assertIsNone(extract_required_yoe("Must be at least 18 years old."))

        cases = [
            ("Threat Intelligence Platform Engineer", "Remote - US", "3+ years of Python experience", False),
            ("Principal Software Engineer, Benefits", "Remote - US", "12+ years of Rails experience", False),
            ("Staff Software Engineer, Platform", "Remote - US", "5+ years of Python experience", False),
            ("Software Engineer, User Database Infrastructure", "Remote - US", "You bring 10+ years of experience building databases.", False),
            ("Senior Fullstack Software Engineer (React / Node.js)", "Remote - US", "Looking for 8+ years of hands-on React and Node, AWS serverless experience.", False),
            ("Software Engineer, Infrastructure Security", "Remote - US", "3+ years of Go experience", False),
            ("Software Engineer - Machine Learning", "Remote - US", "3+ years of Python experience", False),
            ("Software Engineer, Trust & Safety", "Remote - US", "3+ years of software engineering experience building APIs in Python and PostgreSQL.", True),
            ("Software Engineer, CDP - Payment Acceptance", "Remote - US", "3+ years of full-stack Rails and React experience.", True),
            ("Product Engineer", "Remote - US", "2-5 years of experience building customer-facing web apps in TypeScript and React.", True),
        ]
        for title, loc, desc, expected in cases:
            res = score_job_against_profile({"title": title, "location": loc, "description_text": desc}, self.profile)
            self.assertEqual(res["is_relevant"], expected, f"Failed for {title!r} ({desc!r}): got {res['is_relevant']}")

    def test_smartrecruiters_and_workable_fetchers(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from core.services.pipeline import fetch_smartrecruiters, fetch_workable
        from core.services.scoring import detect_ats_type

        self.assertEqual(detect_ats_type("https://jobs.smartrecruiters.com/Acme/123"), "smartrecruiters")
        self.assertEqual(detect_ats_type("https://apply.workable.com/j/ABC123/apply"), "workable")

        # Mock SmartRecruiters list + detail responses
        sr_list = MagicMock(status_code=200)
        sr_list.json.return_value = {
            "content": [
                {
                    "id": "999111",
                    "name": "Software Engineer, Backend",
                    "ref": "https://api.smartrecruiters.com/v1/companies/Acme/postings/999111",
                    "releasedDate": "2026-12-28T10:00:00Z",
                    "department": {"label": "Platform"},
                    "location": {"fullLocation": "San Francisco, CA, United States", "remote": True},
                },
                {"id": "999112", "name": "Account Executive"},  # skipped by SWE filter
            ]
        }
        sr_detail = MagicMock(status_code=200)
        sr_detail.json.return_value = {
            "postingUrl": "https://jobs.smartrecruiters.com/Acme/999111-swe",
            "applyUrl": "https://jobs.smartrecruiters.com/Acme/999111-swe?oga=true",
            "jobAd": {"sections": {"jobDescription": {"title": "Description", "text": "<p>Python and PostgreSQL $150,000 - $180,000</p>"}}},
        }
        sr_client = MagicMock()
        sr_client.get.side_effect = [sr_list, sr_detail]
        sr_rows = fetch_smartrecruiters(sr_client, SimpleNamespace(name="Acme", identifier="Acme"))
        self.assertEqual(len(sr_rows), 1)
        self.assertEqual(sr_rows[0]["ats_type"], "smartrecruiters")
        self.assertEqual(sr_rows[0]["apply_url"], "https://jobs.smartrecruiters.com/Acme/999111-swe?oga=true")
        self.assertEqual(sr_rows[0]["salary_min"], 150000)

        # Mock Workable widget response
        wk_resp = MagicMock(status_code=200)
        wk_resp.json.return_value = {
            "jobs": [
                {
                    "shortcode": "W123",
                    "title": "Full-Stack Software Engineer",
                    "department": "Engineering",
                    "city": "Portland",
                    "state": "OR",
                    "country": "United States",
                    "telecommuting": True,
                    "url": "https://apply.workable.com/j/W123",
                    "application_url": "https://apply.workable.com/j/W123/apply",
                    "published_on": "2026-12-29",
                    "description": "<p>Rails, React, PostgreSQL. $145,000 - $175,000</p>",
                },
                {"shortcode": "W124", "title": "Product Designer"},
            ]
        }
        wk_client = MagicMock()
        wk_client.get.return_value = wk_resp
        wk_rows = fetch_workable(wk_client, SimpleNamespace(name="Beta", identifier="beta"))
        self.assertEqual(len(wk_rows), 1)
        self.assertEqual(wk_rows[0]["ats_type"], "workable")
        self.assertEqual(wk_rows[0]["apply_url"], "https://apply.workable.com/j/W123/apply")
        self.assertIn("Remote", wk_rows[0]["location"])
        self.assertEqual(wk_rows[0]["salary_max"], 175000)

    def test_open_ended_qa_with_company_research(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from core.services.company_research import gather_company_context

        # 1. Company research discovers engineering blog link and ignores blocked/403 pages
        home_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        home_resp.text = """<html><head><title>Acme Cloud</title>
          <meta name="description" content="Acme builds fast developer databases for modern product teams.">
        </head><body>
          <p>We help small engineering teams ship dependable PostgreSQL workloads without babysitting infrastructure.</p>
          <a href="/engineering">Engineering Blog</a>
        </body></html>"""
        about_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        about_resp.text = """<html><head><title>About Acme Cloud</title></head><body>
          <p>Our mission is to make reliable database operations calm and boring for small product teams.</p>
        </body></html>"""
        blog_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        blog_resp.text = """<html><head><title>Acme Engineering</title></head><body>
          <h1>How we reduced tail latency with connection pooling</h1>
          <p>Our engineers write candidly about PostgreSQL reliability, pragmatic tradeoffs, and zero-downtime migrations.</p>
        </body></html>"""

        def fake_get(url: str):
            if url.endswith("/about"):
                return about_resp
            if url.endswith("/engineering"):
                return blog_resp
            return home_resp

        fake_client = MagicMock()
        fake_client.get.side_effect = fake_get

        fake_job = SimpleNamespace(
            company="Acme Cloud",
            url="https://jobs.ashbyhq.com/acme/123",
            source=SimpleNamespace(website_url="https://acmecloud.example"),
        )
        ctx = gather_company_context(fake_job, use_cache=False, client=fake_client)
        self.assertIn("PostgreSQL", ctx["text"])
        self.assertIn("calm and boring", ctx["text"])
        self.assertIn("connection pooling", ctx["text"])
        self.assertEqual(len(ctx["sources"]), 3)
        labels = [s["label"] for s in ctx["sources"]]
        self.assertIn("About / Mission", labels)
        self.assertIn("Engineering / Blog", labels)

        # 2. Deterministic open-ended draft + endpoint + em-dash stripping on LLM output
        self.profile.voice_and_interests = "15+ years as a general contractor before software engineering. Direct and grounded."
        self.profile.save(update_fields=["voice_and_interests"])

        with patch("core.services.company_research.gather_company_context", return_value=ctx):
            resp = self.client.post(
                reverse("core:draft_open_ended_answer", args=[self.job.pk]),
                {"question": "What is something you built that you are proud of?"},
            )
            self.assertEqual(resp.status_code, 302)
            self.assertIn("tab=qa", resp.url)
            pkt = self.job.active_packet
            self.assertIsNotNone(pkt)
            custom = [q for q in pkt.form_answers_json if q.get("custom")]
            self.assertEqual(len(custom), 1)
            self.assertNotIn("—", custom[0]["answer"])
            self.assertEqual(len(custom[0]["sources"]), 3)

            # LLM path passes voice_and_interests + company context and strips stray em dashes
            with patch(
                "core.services.tailoring.call_llm_json",
                return_value=({"answer": "I built search at Acme Corp — cutting lookups under a second — which fits Acme's focus."}, "llm:gemini:test"),
            ) as mock_llm:
                resp2 = self.client.post(
                    reverse("core:draft_open_ended_answer", args=[self.job.pk]),
                    {"question": "What is something you built that you are proud of?", "extra_notes": "Focus on search latency"},
                )
                self.assertEqual(resp2.status_code, 302)
                sent_payload = mock_llm.call_args[0][1]
                self.assertIn("general contractor", sent_payload)
                self.assertIn("connection pooling", sent_payload)

            pkt.refresh_from_db()
            custom2 = [q for q in pkt.form_answers_json if q.get("custom")]
            self.assertEqual(len(custom2), 1)  # replaced in place, no duplicate
            self.assertNotIn("—", custom2[0]["answer"])
            self.assertEqual(custom2[0]["mode"], "llm:gemini:test")

    def test_ashby_timezone_country_and_drafted_qa(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from core.services.applier import _prefill_single_page
        from core.services.pdf_gen import _resolve_chrome_executable

        self.profile.common_answers_json = {"country": "United States"}
        self.profile.portfolio_url = "https://example.dev"
        self.profile.save(update_fields=["common_answers_json", "portfolio_url"])

        packet = SimpleNamespace(
            resume_pdf_path="",
            cover_letter_pdf_path="",
            cover_letter_text="",
            form_answers_json=[
                {
                    "question": "Tell us about a system you built that had to automatically decide something, like flagging, blocking, ranking, or routing. How did you know it was making the right calls?",
                    "answer": "At Acme Corp I owned global admin search using Elasticsearch.",
                    "custom": True,
                }
            ],
        )

        mock_html = """<!DOCTYPE html>
<html><body>
  <div class="ashby-application-form-field-entry">
    <label for="q_sys">Tell us about a system you built that had to automatically decide something, like flagging, blocking, ranking, or routing. How did you know it was making the right calls?*</label>
    <textarea id="q_sys"></textarea>
  </div>
  <div class="ashby-application-form-field-entry" id="tz_am">
    <label>Are you in an Americas time zone?*</label>
    <button type="button" id="tz_am_yes">Yes</button>
    <button type="button" id="tz_am_no">No</button>
    <input type="checkbox" style="display:none">
  </div>
  <div class="ashby-application-form-field-entry" id="tz_eu">
    <label>Are you in an European time zone?*</label>
    <button type="button" id="tz_eu_yes">Yes</button>
    <button type="button" id="tz_eu_no">No</button>
    <input type="checkbox" style="display:none">
  </div>
  <div class="ashby-application-form-field-entry">
    <label for="q_country">What country are you based in?*</label>
    <input id="q_country" type="text" role="combobox" aria-haspopup="listbox" placeholder="Start typing...">
    <div id="lb_country" role="listbox" style="display:none">
      <div role="option" class="opt">United States Minor Outlying Islands</div>
      <div role="option" class="opt">United States</div>
    </div>
  </div>
  <div class="ashby-application-form-field-entry">
    <label for="q_other">Other</label>
    <div class="ashby-application-form-question-description"><p>Portfolio, personal website, etc.</p></div>
    <div><input id="q_other" type="text" placeholder="Type here..."></div>
  </div>
  <script>
    window._tzAm = '';
    window._tzEu = '';
    document.getElementById('tz_am_yes').addEventListener('click', () => { window._tzAm = 'Yes'; });
    document.getElementById('tz_am_no').addEventListener('click', () => { window._tzAm = 'No'; });
    document.getElementById('tz_eu_yes').addEventListener('click', () => { window._tzEu = 'Yes'; });
    document.getElementById('tz_eu_no').addEventListener('click', () => { window._tzEu = 'No'; });
    const c = document.getElementById('q_country');
    const lb = document.getElementById('lb_country');
    c.addEventListener('click', () => { lb.style.display = 'block'; });
    lb.querySelectorAll('[role="option"]').forEach(opt => {
      opt.addEventListener('click', () => { c.value = opt.textContent; lb.style.display = 'none'; });
    });
  </script>
</body></html>"""

        shot = Path("/tmp/test_ashby_tz.png")
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = _resolve_chrome_executable()
            if exe:
                kwargs["executable_path"] = exe
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(mock_html, wait_until="load")
            with patch.object(page, "goto", return_value=None):
                _prefill_single_page(page, self.job, packet, self.profile, "about:blank", shot)
            self.assertEqual(page.locator("#q_sys").input_value(), "At Acme Corp I owned global admin search using Elasticsearch.")
            self.assertEqual(page.evaluate("() => window._tzAm"), "Yes")
            self.assertEqual(page.evaluate("() => window._tzEu"), "No")
            self.assertEqual(page.locator("#q_country").input_value(), "United States")
            self.assertEqual(page.locator("#q_other").input_value(), "https://example.dev")
            browser.close()
        shot.unlink(missing_ok=True)

        from core.services.applier import _pick_other_link_url

        self.profile.portfolio_url = "https://portfolio.example.com"
        self.profile.secondary_portfolio_url = "https://realtime-project.example.com/"
        self.profile.save(update_fields=["portfolio_url", "secondary_portfolio_url"])

        infra_job = SimpleNamespace(
            title="Platform Engineer",
            description_text="Build low-latency WebSocket streaming and horizontal scaling with Redis and Docker.",
        )
        self.assertEqual(_pick_other_link_url(infra_job, self.profile), "https://realtime-project.example.com/")
        product_job = SimpleNamespace(
            title="Product Engineer",
            description_text="Ship customer-facing dashboards in Ruby on Rails, React, and PostgreSQL.",
        )
        self.assertEqual(_pick_other_link_url(product_job, self.profile), "https://portfolio.example.com")

    def test_greenhouse_chime_variants(self) -> None:
        from unittest.mock import patch
        from playwright.sync_api import sync_playwright
        from core.services.applier import _prefill_single_page, _veteran_candidates
        from core.services.pdf_gen import _resolve_chrome_executable

        self.assertIn("No, I am not a veteran", _veteran_candidates("I am not a protected veteran"))

        self.profile.common_answers_json = {
            "country": "United States",
            "eeo_veteran": "I am not a protected veteran",
            "eeo_gender": "Man",
            "eeo_disability": "No",
        }
        self.profile.save(update_fields=["common_answers_json"])

        mock_html = """<!DOCTYPE html>
<html><body>
  <div class="select">
    <div class="select__container">
      <label for="country">Country*</label>
      <div class="select__control"><span class="select__single-value">United States +1</span>
        <input id="country" role="combobox" aria-controls="lb_phone">
      </div>
      <div id="lb_phone" role="listbox" class="select__menu-list" style="display:none">
        <div role="option" class="select__option">United States +1</div>
      </div>
    </div>
  </div>

  <div>
    <div class="select">
      <div class="select__container">
        <label for="q_country">Country*</label>
        <div class="select__control"><span class="select__single-value"></span>
          <input id="q_country" role="combobox" aria-controls="lb_res">
        </div>
        <div id="lb_res" role="listbox" class="select__menu-list" style="display:none">
          <div role="option" class="select__option">Canada</div>
          <div role="option" class="select__option">United States of America</div>
        </div>
      </div>
    </div>
    <div class="body"><div id="q_country-description" class="question-description"><p>Your country of residence</p></div></div>
  </div>

  <div class="select select__container">
    <label for="q_elig">Are you currently eligible to work legally in the United States of America?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_elig" role="combobox" aria-controls="lb_elig"></div>
    <div id="lb_elig" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">No</div><div role="option" class="select__option">Yes</div>
    </div>
  </div>

  <div class="select select__container">
    <label for="q_imm">Do you now or in the future require immigration support or visa sponsorship to continue working in the United States?*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_imm" role="combobox" aria-controls="lb_imm"></div>
    <div id="lb_imm" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">No</div><div role="option" class="select__option">Yes</div>
    </div>
  </div>

  <div class="select select__container">
    <label for="q_vet">Veteran Status:*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_vet" role="combobox" aria-controls="lb_vet"></div>
    <div id="lb_vet" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes, I am a veteran</div>
      <div role="option" class="select__option">No, I am not a veteran</div>
    </div>
  </div>

  <div class="select select__container">
    <label for="q_gen">I identify my gender as:*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_gen" role="combobox" aria-controls="lb_gen"></div>
    <div id="lb_gen" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Man</div><div role="option" class="select__option">Woman</div>
    </div>
  </div>

  <div class="select select__container">
    <label for="q_dis">I have a disability:*</label>
    <div class="select__control"><span class="select__single-value"></span><input id="q_dis" role="combobox" aria-controls="lb_dis"></div>
    <div id="lb_dis" role="listbox" class="select__menu-list" style="display:none">
      <div role="option" class="select__option">Yes</div><div role="option" class="select__option">No</div>
    </div>
  </div>

  <script>
    document.querySelectorAll('input[role="combobox"]').forEach(cb => {
      const lb = document.getElementById(cb.getAttribute('aria-controls'));
      const sv = cb.closest('.select__control').querySelector('.select__single-value');
      cb.addEventListener('click', () => { lb.style.display = 'block'; });
      lb.addEventListener('click', (e) => {
        const opt = e.target.closest('[role="option"]');
        if (!opt) return;
        sv.textContent = opt.textContent.trim();
        cb.value = '';
        lb.style.display = 'none';
      });
    });
  </script>
</body></html>"""

        shot = Path("/tmp/test_chime_vars.png")
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = _resolve_chrome_executable()
            if exe:
                kwargs["executable_path"] = exe
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_content(mock_html, wait_until="load")
            with patch.object(page, "goto", return_value=None):
                _prefill_single_page(page, self.job, None, self.profile, "about:blank", shot)

            def sv(cid: str) -> str:
                return page.locator(f"#{cid}").locator("xpath=ancestor::div[contains(@class,'select__control')]").locator(".select__single-value").inner_text().strip()

            self.assertEqual(sv("q_country"), "United States of America")
            self.assertEqual(sv("q_elig"), "Yes")
            self.assertEqual(sv("q_imm"), "No")
            self.assertEqual(sv("q_vet"), "No, I am not a veteran")
            self.assertEqual(sv("q_gen"), "Man")
            self.assertEqual(sv("q_dis"), "No")
            browser.close()
        shot.unlink(missing_ok=True)

    def test_bulk_source_import(self) -> None:
        from core.models import JobSource
        from core.services.pipeline import parse_board_entry

        self.assertEqual(
            parse_board_entry("https://boards.greenhouse.io/acme-corp/jobs/12345"),
            ("Acme Corp", "greenhouse", "acme-corp", "https://job-boards.greenhouse.io/acme-corp"),
        )
        self.assertEqual(
            parse_board_entry("https://job-boards.greenhouse.io/embed/job_app?for=coinbase&token=8164730"),
            ("Coinbase", "greenhouse", "coinbase", "https://job-boards.greenhouse.io/coinbase"),
        )
        self.assertEqual(
            parse_board_entry("My Startup | ashby:my-startup"),
            ("My Startup", "ashby", "my-startup", "https://jobs.ashbyhq.com/my-startup"),
        )
        self.assertEqual(
            parse_board_entry("lever:wealthfront"),
            ("Wealthfront", "lever", "wealthfront", "https://jobs.lever.co/wealthfront"),
        )
        self.assertEqual(
            parse_board_entry("https://jobs.smartrecruiters.com/Canva/123"),
            ("Canva", "smartrecruiters", "Canva", "https://jobs.smartrecruiters.com/Canva"),
        )
        self.assertEqual(
            parse_board_entry("https://acme.workable.com/"),
            ("Acme", "workable", "acme", "https://apply.workable.com/acme/"),
        )
        self.assertIsNone(parse_board_entry("# comment line"))
        self.assertIsNone(parse_board_entry("https://example.com/random-page"))

        paste = "\n".join([
            "# test batch",
            "https://boards.greenhouse.io/newco-one",
            "newco-two | ashby:newco-two",
            "https://boards.greenhouse.io/newco-one",  # duplicate inside batch
            "https://example.com/not-an-ats",
        ])
        resp = self.client.post(reverse("core:bulk_import_sources"), {"boards_text": paste})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(JobSource.objects.filter(source_type="greenhouse", identifier="newco-one").exists())
        self.assertTrue(JobSource.objects.filter(source_type="ashby", identifier="newco-two").exists())

        # Re-posting same lines reports existing instead of duplicating
        resp2 = self.client.post(reverse("core:bulk_import_sources"), {"boards_text": "greenhouse:newco-one"})
        self.assertEqual(resp2.status_code, 302)
        self.assertEqual(JobSource.objects.filter(source_type="greenhouse", identifier="newco-one").count(), 1)

    def test_manual_import_query_prefill_and_bookmarklet(self) -> None:
        resp = self.client.get(
            reverse("core:manual_import"),
            {
                "url": "https://job-boards.greenhouse.io/acme/jobs/555",
                "title": "Software Engineer, Backend",
                "company": "Acme",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "https://job-boards.greenhouse.io/acme/jobs/555")
        self.assertContains(resp, "Software Engineer, Backend")
        self.assertContains(resp, "Acme")
        self.assertContains(resp, "+ Save to JobPilot")
        self.assertContains(resp, "javascript:(function(){")
        self.assertContains(resp, "http://testserver/import/")

    def test_llm_priority_fallback_and_model_compat(self) -> None:
        from unittest.mock import patch
        import httpx
        from django.test import override_settings
        from core.services.llm import (
            _anthropic_supports_sampling,
            _extract_anthropic_text,
            _gemini_supports_temperature,
            call_llm_json,
            get_last_llm_error,
            get_llm_status,
        )

        self.assertFalse(_anthropic_supports_sampling("claude-sonnet-5-6"))
        self.assertFalse(_anthropic_supports_sampling("claude-opus-4-7"))
        self.assertTrue(_anthropic_supports_sampling("claude-3-5-haiku-20241022"))
        self.assertFalse(_gemini_supports_temperature("gemini-3.8-flash"))
        self.assertTrue(_gemini_supports_temperature("gemini-2.5-flash"))

        self.assertEqual(
            _extract_anthropic_text({
                "content": [
                    {"type": "thinking", "thinking": "internal"},
                    {"type": "text", "text": '{"cover_letter_text": "Hi team"}'},
                ]
            }),
            '{"cover_letter_text": "Hi team"}',
        )

        with override_settings(
            LLM_PROVIDER="auto",
            ANTHROPIC_API_KEY="sk-ant-test",
            ANTHROPIC_MODEL="claude-sonnet-5-6",
            GEMINI_API_KEY="gem-test",
            GEMINI_MODEL="gemini-3.8-flash",
            OPENAI_API_KEY="",
        ):
            status = get_llm_status()
            self.assertEqual(status["active"], "anthropic")
            self.assertEqual(status["model"], "claude-sonnet-5-6")

            seen_payloads: list[dict] = []

            def fake_post(url, headers=None, json=None):
                seen_payloads.append({"url": url, "json": json})
                if "anthropic" in url:
                    req = httpx.Request("POST", url)
                    return httpx.Response(500, text="temporary outage", request=req)
                req = httpx.Request("POST", url)
                return httpx.Response(
                    200,
                    json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]},
                    request=req,
                )

            with patch.object(httpx.Client, "post", side_effect=fake_post):
                data, mode = call_llm_json("sys", "user", temperature=0.75, effort="medium")
            self.assertEqual(data, {"ok": True})
            self.assertEqual(mode, "llm:gemini:gemini-3.8-flash")
            self.assertEqual(get_last_llm_error(), "")
            self.assertNotIn("temperature", seen_payloads[0]["json"])
            self.assertEqual(seen_payloads[0]["json"]["output_config"], {"effort": "medium"})
            self.assertNotIn("temperature", seen_payloads[1]["json"]["generationConfig"])

            # When all configured providers fail, last error is captured instead of swallowed
            def always_fail(url, headers=None, json=None):
                return httpx.Response(404, text="model not found", request=httpx.Request("POST", url))

            with patch.object(httpx.Client, "post", side_effect=always_fail):
                data, mode = call_llm_json("sys", "user")
            self.assertIsNone(data)
            self.assertEqual(mode, "deterministic")
            self.assertIn("anthropic/claude-sonnet-5-6: HTTP 404", get_last_llm_error())
            self.assertIn("gemini/gemini-3.8-flash: HTTP 404", get_last_llm_error())

    def test_expanded_personal_hooks_and_false_positive_guards(self) -> None:
        from core.services.tailoring import _detect_personal_hook

        self.profile.personal_hooks_json = [
            {
                "domain": "motorcycling",
                "pattern": r"\b(?:motorcycles?|motorcycling|powersports|riding gear)\b",
                "hook": "I ride motorcycles outside of work.",
            },
            {
                "domain": "fitness",
                "pattern": r"\b(?:fitness|strength training|kettlebells?|workouts?)\b",
                "hook": "I train in kettlebell sport.",
            },
            {
                "domain": "ttrpg",
                "pattern": r"\b(?:tabletop|ttrpgs?|role-?playing games?|d&d)\b",
                "hook": "I play tabletop RPGs.",
            },
            {
                "domain": "education",
                "pattern": r"\b(?:developer education|online learning|curriculum)\b",
                "hook": "I enjoy mentoring developers.",
            },
            {
                "domain": "sf_bay",
                "location_bucket": "sf_bay",
                "pattern": r"\b(?:san francisco|bay area)\b",
                "hook": "I have roots in the Bay Area.",
            },
            {
                "domain": "portland",
                "location_bucket": "portland",
                "pattern": r"\b(?:portland|oregon)\b",
                "hook": "I live in Portland.",
            },
        ]

        def mk(title: str, company: str, desc: str, location: str = "Remote (US)", bucket: str = "remote") -> Job:
            return Job(
                title=title,
                company=company,
                description_text=desc,
                location=location,
                location_bucket=bucket,
                url="https://example.com/job",
                dedupe_key=f"{company}:{title}",
            )

        self.assertEqual(_detect_personal_hook(mk("Backend Engineer", "MotoCo", "Build software for motorcycle riders."), self.profile)[0], "motorcycling")
        self.assertEqual(_detect_personal_hook(mk("Software Engineer", "BellFit", "Strength training and kettlebell workout tracking."), self.profile)[0], "fitness")
        self.assertEqual(_detect_personal_hook(mk("Full-Stack Engineer", "RollHQ", "A virtual tabletop platform for tabletop RPGs and D&D."), self.profile)[0], "ttrpg")
        self.assertEqual(_detect_personal_hook(mk("Software Engineer", "LearnLoop", "Developer education and online learning curriculum."), self.profile)[0], "education")
        self.assertEqual(_detect_personal_hook(mk("Software Engineer", "BayCo", "Core web APIs.", "San Francisco, CA", "sf_bay"), self.profile)[0], "sf_bay")
        self.assertEqual(_detect_personal_hook(mk("Software Engineer", "RoseCo", "Core web APIs.", "Portland, OR", "portland"), self.profile)[0], "portland")

        # False-positive guards: stock option "exercise" and delivery "rider" must not trigger hobby hooks
        self.assertIsNone(_detect_personal_hook(mk("Software Engineer", "FinCo", "Equity package lets you exercise your options after vesting."), self.profile)[0])
        self.assertIsNone(_detect_personal_hook(mk("Software Engineer", "LogiCo", "Contract rider clauses and insurance riders."), self.profile)[0])

    def test_seed_jobpilot_loads_local_profile_file(self) -> None:
        import json, tempfile
        from core.management.commands.seed_jobpilot import Command

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            json.dump({"full_name": "Local User", "email": "local@example.com"}, tmp)
            tmp_path = tmp.name
        try:
            loaded, label = Command()._load_profile_data(tmp_path)
            self.assertEqual(loaded["full_name"], "Local User")
            self.assertEqual(label, tmp_path)
        finally:
            Path(tmp_path).unlink(missing_ok=True)

    def test_dedicated_cover_letter_pass_uses_company_research_and_angles(self) -> None:
        from unittest.mock import patch
        from core.services.tailoring import generate_cover_letter

        self.profile.voice_and_interests = "15+ years general contractor. Ride motorcycles. Kettlebell sport. SF Bay Area roots."
        self.profile.ai_workflow = "Parallel Claude Code agents with line-by-line review."
        self.profile.save(update_fields=["voice_and_interests", "ai_workflow"])

        captured: list[dict] = []

        def fake_research(job, extra_url="", **kwargs):
            return {
                "text": "[Engineering Blog: https://acme-moto.io/blog]\nWe rebuilt our real-time ride telemetry pipeline in Python and PostgreSQL.",
                "sources": [{"label": "Engineering Blog", "url": "https://acme-moto.io/blog"}],
                "cached": False,
            }

        def fake_llm(sys_p, user_p, **kwargs):
            captured.append({"system": sys_p, "user": user_p, "kwargs": kwargs})
            return (
                {"cover_letter_text": "Hi MotoHQ team,\n\nI ride motorcycles outside of work — rebuilding ride telemetry caught my eye.\n\nBest,\nJordan Test"},
                "llm:anthropic:claude-sonnet-5-6",
            )

        with patch("core.services.company_research.gather_company_context", side_effect=fake_research), \
             patch("core.services.tailoring.call_llm_json", side_effect=fake_llm):
            res = generate_cover_letter(
                self.job,
                self.profile,
                angle="story",
                extra_url="https://acme-moto.io/blog",
                save_to_packet=False,
            )

        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["kwargs"].get("temperature"), 0.75)
        self.assertEqual(captured[0]["kwargs"].get("effort"), "medium")
        self.assertIn("ride telemetry pipeline", captured[0]["user"])
        self.assertIn("Kettlebell sport", captured[0]["user"])
        self.assertIn("Parallel Claude Code agents", captured[0]["user"])
        self.assertIn("background_themes", captured[0]["user"])
        self.assertIn("company_mission_and_blog_context", captured[0]["user"])
        self.assertNotIn("suggested_opener", captured[0]["user"])
        self.assertNotIn("matched_keywords", captured[0]["user"])
        self.assertNotIn("certifications", captured[0]["user"])
        self.assertIn("Do NOT repeat or summarize the resume", captured[0]["system"])
        self.assertIn("Lead with ONE genuine personal or values-based connection", captured[0]["system"])
        self.assertNotIn("—", res["cover_letter_text"])
        self.assertEqual(res["mode"], "llm:anthropic:claude-sonnet-5-6")
        self.assertEqual(res["angle"], "story")
        self.assertEqual(res["sources"], [{"label": "Engineering Blog", "url": "https://acme-moto.io/blog"}])

        # Verify About/Mission link discovery works
        from core.services.company_research import _discover_about_mission_links
        links = _discover_about_mission_links(
            "https://notion.so",
            '<a href="/about">About us</a><a href="https://notion.so/mission">Mission</a><a href="/pricing">Pricing</a>',
        )
        self.assertEqual(links, ["https://notion.so/about", "https://notion.so/mission"])

        # Concise deterministic fallback trims to tight 2-body-block shape
        concise_res = generate_cover_letter(
            self.job,
            self.profile,
            angle="concise",
            use_company_research=False,
            save_to_packet=False,
        )
        self.assertEqual(concise_res["angle"], "concise")
        self.assertLessEqual(len([p for p in concise_res["cover_letter_text"].split("\n\n") if p.strip()]), 4)

    def test_regenerate_cover_letter_view_and_error_warning(self) -> None:
        from unittest.mock import patch
        import httpx
        from django.test import override_settings

        packet = generate_tailored_packet(self.job, self.profile, render_pdfs=False)

        def fake_research(job, extra_url="", **kwargs):
            return {
                "text": "[Engineering Blog: https://acme.io/blog]\nBuilt low-latency event routing.",
                "sources": [{"label": "Engineering Blog", "url": "https://acme.io/blog"}],
                "cached": False,
            }

        def fail_post(url, headers=None, json=None):
            return httpx.Response(404, text="model retired", request=httpx.Request("POST", url))

        with override_settings(
            LLM_PROVIDER="auto",
            ANTHROPIC_API_KEY="sk-ant-test",
            ANTHROPIC_MODEL="claude-sonnet-5-6",
            GEMINI_API_KEY="",
            OPENAI_API_KEY="",
        ), patch("core.services.company_research.gather_company_context", side_effect=fake_research), \
             patch.object(httpx.Client, "post", side_effect=fail_post):
            resp = self.client.post(
                reverse("core:regenerate_cover_letter", args=[self.job.pk]),
                {"angle": "problem", "extra_url": "https://acme.io/blog"},
                follow=True,
            )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "LLM call failed and fell back to deterministic mode")
        self.assertContains(resp, "Engineering Blog")
        self.assertContains(resp, "btn-regenerate-cover")
        packet.refresh_from_db()
        self.assertEqual(packet.cover_letter_angle, "problem")
        self.assertEqual(packet.cover_letter_sources_json, [{"label": "Engineering Blog", "url": "https://acme.io/blog"}])

    def test_description_html_sanitizer_and_devtools_route(self) -> None:
        from core.services.html_sanitize import sanitize_description_html

        dirty = (
            '<div onclick="alert(1)" style="color:red">'
            '<p>Build <strong>great</strong> APIs with <a href="https://example.com/docs" onclick="evil()">docs</a> '
            'and <a href="javascript:alert(2)"><b>bad link</b></a>.</p>'
            '<iframe src="https://www.youtube.com/embed/vkpYpWfEK5s">fallback</iframe>'
            '<script>fetch("https://googleads.g.doubleclick.net/pagead/id")</script>'
            '<style>body { display: none; }</style>'
            '<img src="https://tracker.example/pixel.gif" onerror="alert(3)">'
            '<svg onload="alert(4)"><text>svg</text></svg>'
            '<ul><li>One</li><li>Two</li></ul>'
            '</div>'
        )
        clean = sanitize_description_html(dirty)
        self.assertIn("<p>Build <strong>great</strong> APIs", clean)
        self.assertIn('<a href="https://example.com/docs" target="_blank" rel="noopener noreferrer">docs</a>', clean)
        self.assertIn("<b>bad link</b>", clean)
        self.assertIn("<ul><li>One</li><li>Two</li></ul>", clean)
        for forbidden in ("<iframe", "youtube.com", "<script", "doubleclick", "<style", "<img", "pixel.gif", "<svg", "onclick", "onerror", "onload", "javascript:", "style=", "fallback"):
            self.assertNotIn(forbidden, clean)

        # Verify job_detail renders sanitized HTML without embedding iframes or scripts
        self.job.description_html = dirty
        self.job.save(update_fields=["description_html"])
        resp = self.client.get(reverse("core:job_detail", args=[self.job.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "youtube.com/embed/vkpYpWfEK5s")
        self.assertNotContains(resp, "doubleclick.net")
        self.assertContains(resp, "Build <strong>great</strong> APIs")

        # Chrome DevTools well-known probe returns quiet 204
        dt_resp = self.client.get("/.well-known/appspecific/com.chrome.devtools.json")
        self.assertEqual(dt_resp.status_code, 204)

    def test_resume_import_view_and_parser(self) -> None:
        from unittest.mock import patch

        self.profile.common_answers_json = {"custom_rules": {"Fav editor": "Neovim"}}
        self.profile.is_placeholder = True
        self.profile.save(update_fields=["common_answers_json", "is_placeholder"])

        sample_text = (
            "Taylor Morgan\nSoftware Engineer\ntaylor@example.com | (555) 234-5678\n"
            "linkedin.com/in/taylor-morgan | github.com/taylormorgan\n"
            "Built Python/Django APIs and React frontends."
        )

        # Deterministic mode extracts contact info & raw text without losing custom_rules
        resp = self.client.post(
            reverse("core:import_resume"),
            {"resume_text": sample_text, "cover_letter_examples": "I like calm, reliable software."},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.email, "taylor@example.com")
        self.assertEqual(self.profile.phone, "(555) 234-5678")
        self.assertEqual(self.profile.linkedin_url, "https://linkedin.com/in/taylor-morgan")
        self.assertEqual(self.profile.github_url, "https://github.com/taylormorgan")
        self.assertEqual(self.profile.cover_letter_examples, "I like calm, reliable software.")
        self.assertEqual(self.profile.common_answers_json["custom_rules"]["Fav editor"], "Neovim")
        self.assertFalse(self.profile.is_placeholder)

        # LLM mode populates structured Experience/Skills/Projects and syncs current_company
        fake_parsed = {
            "full_name": "Taylor Morgan",
            "headline": "Backend Software Engineer",
            "summary": "Engineer building reliable web APIs.",
            "skills_json": {"Languages": ["Python", "TypeScript"]},
            "experience_json": [
                {"title": "Senior Engineer", "company": "WidgetCo", "dates": "2023 - Present", "bullets": ["Shipped APIs."]}
            ],
            "projects_json": [{"name": "CLI Tool", "tech": "Python", "description": "Fast CLI."}],
            "education_json": [],
            "certifications_json": ["AWS CCP"],
            "target_stacks": ["Python", "Django", "PostgreSQL"],
        }
        with patch("core.services.resume_import.call_llm_json", return_value=(fake_parsed, "llm:anthropic:test")):
            resp2 = self.client.post(reverse("core:import_resume"), {"resume_text": sample_text}, follow=True)
        self.assertEqual(resp2.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.headline, "Backend Software Engineer")
        self.assertEqual(self.profile.experience_json[0]["company"], "WidgetCo")
        self.assertEqual(self.profile.common_answers_json["current_company"], "WidgetCo")
        self.assertEqual(self.profile.common_answers_json["custom_rules"]["Fav editor"], "Neovim")

    def test_profile_visual_editors_mounted(self) -> None:
        resp = self.client.get(reverse("core:profile"))
        self.assertEqual(resp.status_code, 200)
        for mount_id in (
            "profile-main-form",
            "skills-visual-editor",
            "experience-visual-editor",
            "projects-visual-editor",
            "education-visual-editor",
            "hooks-visual-editor",
            "id_skills_raw_json",
            "id_experience_raw_json",
            "id_projects_raw_json",
            "id_education_raw_json",
            "id_personal_hooks_raw_json",
        ):
            self.assertContains(resp, mount_id)
        self.assertContains(resp, "profile_editors.js")

    def test_setup_checklist_and_test_llm_view(self) -> None:
        from unittest.mock import patch

        resp = self.client.get(reverse("core:profile"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "setup-checklist-card")
        self.assertContains(resp, "btn-test-llm")
        self.assertContains(resp, "Setup Checklist")

        # 1. No LLM key configured
        with patch("core.views.get_llm_status", return_value={"is_llm_live": False, "active": "deterministic", "model": "none"}):
            r_none = self.client.post(reverse("core:test_llm"), follow=True)
        self.assertContains(r_none, "No LLM API key is configured")

        # 2. Live key succeeds
        with (
            patch("core.views.get_llm_status", return_value={"is_llm_live": True, "active": "anthropic", "model": "claude-sonnet-5-6"}),
            patch("core.services.llm.call_llm_json", return_value=({"ok": True}, "llm:anthropic:claude-sonnet-5-6")),
        ):
            r_ok = self.client.post(reverse("core:test_llm"), follow=True)
        self.assertContains(r_ok, "LLM connection succeeded via llm:anthropic:claude-sonnet-5-6")

        # 3. Live key fails with visible error
        with (
            patch("core.views.get_llm_status", return_value={"is_llm_live": True, "active": "anthropic", "model": "claude-sonnet-5-6"}),
            patch("core.services.llm.call_llm_json", return_value=(None, "deterministic")),
            patch("core.views.get_last_llm_error", return_value="HTTP 401 invalid x-api-key"),
        ):
            r_fail = self.client.post(reverse("core:test_llm"), follow=True)
        self.assertContains(r_fail, "HTTP 401 invalid x-api-key")

    def test_new_badge_dynamic_stack_chips_and_no_palantir(self) -> None:
        from datetime import timedelta
        from django.utils import timezone
        from core.management.commands.seed_jobpilot import DEFAULT_SOURCES

        # Palantir removed from default seed boards
        self.assertFalse(any("palantir" in s[0].lower() or "palantir" in s[2].lower() for s in DEFAULT_SOURCES))

        # Dynamic stack filter chips come from active profile.target_stacks and cap at 8
        self.profile.headline = "Staff Go Engineer"
        self.profile.min_salary = 185000
        self.profile.prefer_remote = False
        self.profile.preferred_locations = ["Seattle, WA", "Denver, CO"]
        self.profile.target_stacks = [
            "Go", "Kubernetes", "Python", "TypeScript", "React", "PostgreSQL", "Redis", "Docker", "AWS", "Terraform",
        ]
        self.profile.save(
            update_fields=["headline", "min_salary", "prefer_remote", "preferred_locations", "target_stacks"]
        )

        now = timezone.now()
        self.job.status = "new"
        self.job.posted_at = now - timedelta(days=1)
        self.job.save(update_fields=["status", "posted_at"])

        old_job = Job.objects.create(
            source=self.job.source,
            external_id="old-role-1",
            title="Legacy Backend Role",
            company="OldCo",
            url="https://example.com/old",
            status="new",
            is_relevant=True,
            posted_at=now - timedelta(days=10),
        )

        resp = self.client.get(reverse("core:jobs_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ranked for Staff Go Engineer fit")
        self.assertContains(resp, "$185,000+ floor")
        self.assertContains(resp, "Seattle, WA, Denver, CO")
        self.assertNotContains(resp, "Ranked for mid-level backend-leaning full-stack fit")
        self.assertContains(resp, ">Go<")
        self.assertContains(resp, ">Docker<")
        self.assertNotContains(resp, ">AWS<")
        self.assertNotContains(resp, ">Hotwire / Turbo<")
        self.assertNotContains(resp, "Review &amp; Tailor")
        self.assertContains(resp, 'id="btn-nav-toggle"')
        # Only the recent job gets the amber tag-new badge; untouched old job does not show a status=new badge
        self.assertContains(resp, 'class="tag tag-new"', count=1)
        self.assertNotContains(resp, "tag-status-new")
        self.assertContains(resp, old_job.title)

        # Roles older than 60 days (e.g. 300 days) are hidden by default, shown under posted=all
        stale_job = Job.objects.create(
            source=self.job.source,
            external_id="stale-role-1",
            dedupe_key="stale-role-1",
            title="Ancient 10mo Role",
            company="SlowCo",
            url="https://example.com/stale",
            status="new",
            is_relevant=True,
            posted_at=now - timedelta(days=300),
        )
        default_resp = self.client.get(reverse("core:jobs_list"))
        self.assertNotContains(default_resp, stale_job.title)
        all_resp = self.client.get(reverse("core:jobs_list") + "?posted=all")
        self.assertContains(all_resp, stale_job.title)

        profile_resp = self.client.get(reverse("core:profile"))
        self.assertEqual(profile_resp.status_code, 200)
        for marker in ("profile-jump-bar", "section-identity", "section-preferences", "section-resume", "section-autofill", "profile-save-bar"):
            self.assertContains(profile_resp, marker)

        from core.models import JobSource
        JobSource.objects.create(name="AcmeBoard", source_type="greenhouse", identifier="acme-board")
        sources_resp = self.client.get(reverse("core:sources"))
        self.assertEqual(sources_resp.status_code, 200)
        self.assertContains(sources_resp, "mobile-stack-table")
        self.assertContains(sources_resp, "sources-action-row")
        self.assertContains(sources_resp, "sources-layout")

    def test_profile_driven_scoring_and_locations(self) -> None:
        from core.services.scoring import score_job_against_profile

        self.profile.headline = "Staff Go Engineer"
        self.profile.years_experience = 9.0
        self.profile.prefer_remote = False
        self.profile.preferred_locations = ["Austin, TX"]
        self.profile.willing_to_relocate_to = ["Denver, CO"]
        self.profile.target_stacks = ["Go", "Kubernetes"]
        self.profile.target_seniority = ["Staff"]
        self.profile.min_salary = 180000
        self.profile.summary = ""
        self.profile.skills_json = {"Backend": ["Go", "Kubernetes", "PostgreSQL"]}
        self.profile.save()

        # Staff Go role in Austin scores high on location (17), seniority (20), and stack
        austin_res = score_job_against_profile(
            {
                "title": "Staff Go Engineer",
                "location": "Austin, TX (Hybrid)",
                "description_text": "We build distributed systems in Go and Kubernetes.",
                "salary_min": 190000,
                "salary_max": 230000,
            },
            self.profile,
        )
        self.assertEqual(austin_res["score_breakdown"]["location"], 19)
        self.assertEqual(austin_res["score_breakdown"]["seniority"], 20)
        self.assertIn("Local Austin, TX", austin_res["match_summary"])

        # Portland onsite is no longer favored for an Austin user
        portland_res = score_job_against_profile(
            {
                "title": "Staff Go Engineer",
                "location": "Portland, OR",
                "description_text": "Go and Kubernetes.",
            },
            self.profile,
        )
        self.assertEqual(portland_res["score_breakdown"]["location"], 5)
        self.assertNotIn("Local Portland", portland_res["match_summary"])

        # Dynamic Location dropdown shows Austin, TX & Denver, CO — NOT Portland, OR or SF Bay Area
        resp = self.client.get(reverse("core:jobs_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Austin, TX")
        self.assertContains(resp, "Denver, CO")
        self.assertNotContains(resp, ">Portland, OR<")
        self.assertNotContains(resp, ">SF Bay Area<")

        # loc:Austin filter works cleanly
        self.job.location = "Austin, TX"
        self.job.save(update_fields=["location"])
        f_resp = self.client.get(reverse("core:jobs_list") + "?location=loc:Austin")
        self.assertContains(f_resp, self.job.title)
