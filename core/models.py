"""Core data models for JobPilot."""
from __future__ import annotations

from django.db import models
from django.utils import timezone


class CandidateProfile(models.Model):
    """Editable master candidate profile and resume baseline."""

    full_name = models.CharField(max_length=160, default="Your Name")
    headline = models.CharField(
        max_length=240,
        default="Full-Stack Software Engineer",
    )
    email = models.EmailField(default="you@example.com")
    phone = models.CharField(max_length=40, blank=True, default="")
    location = models.CharField(max_length=120, default="")
    linkedin_url = models.URLField(blank=True, default="")
    github_url = models.URLField(blank=True, default="")
    portfolio_url = models.URLField(blank=True, default="")
    secondary_portfolio_url = models.URLField(
        blank=True,
        default="",
        help_text="Optional secondary project or case-study URL picked automatically on matching roles (e.g. systems or infra jobs).",
    )
    secondary_portfolio_keywords = models.CharField(
        max_length=400,
        blank=True,
        default="",
        help_text="Comma-separated role/description keywords that select your secondary portfolio URL instead of your main site.",
    )

    work_authorization = models.CharField(
        max_length=120, default="Authorized to work in the United States"
    )
    needs_sponsorship = models.BooleanField(default=False)
    prefer_remote = models.BooleanField(default=True)
    preferred_locations = models.JSONField(default=list, blank=True)
    willing_to_relocate_to = models.JSONField(default=list, blank=True)
    min_salary = models.PositiveIntegerField(default=140000)
    years_experience = models.FloatField(default=3.0)
    target_seniority = models.JSONField(default=list, blank=True)
    target_stacks = models.JSONField(default=list, blank=True)

    summary = models.TextField(blank=True, default="")
    skills_json = models.JSONField(default=dict, blank=True)
    experience_json = models.JSONField(default=list, blank=True)
    education_json = models.JSONField(default=list, blank=True)
    projects_json = models.JSONField(default=list, blank=True)
    certifications_json = models.JSONField(default=list, blank=True)
    ai_workflow = models.TextField(
        blank=True,
        default="",
        help_text="Optional concise bullet describing your AI-augmented / agentic engineering workflow (rendered in its own section).",
    )
    voice_and_interests = models.TextField(
        blank=True,
        default="",
        help_text="Background, personal interests, personality, and writing-voice notes used when drafting organic answers and cover letters.",
    )
    cover_letter_examples = models.TextField(
        blank=True,
        default="",
        help_text="Optional short excerpts from cover letters or intros you wrote yourself, used as few-shot voice examples.",
    )
    personal_hooks_json = models.JSONField(
        default=list,
        blank=True,
        help_text="Optional list of {domain, pattern, hook} rules for deterministic personal connections when running without an LLM key.",
    )
    raw_resume_text = models.TextField(blank=True, default="")
    common_answers_json = models.JSONField(default=dict, blank=True)

    is_placeholder = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Candidate Profile"
        verbose_name_plural = "Candidate Profiles"

    def __str__(self) -> str:
        return f"{self.full_name} (${self.min_salary:,}+)"

    @classmethod
    def get_active(cls) -> "CandidateProfile | None":
        return cls.objects.order_by("id").first()

    def all_skills_flat(self) -> list[str]:
        skills: list[str] = []
        if isinstance(self.skills_json, dict):
            for vals in self.skills_json.values():
                if isinstance(vals, list):
                    skills.extend(str(v).strip() for v in vals if str(v).strip())
        elif isinstance(self.skills_json, list):
            skills.extend(str(v).strip() for v in self.skills_json if str(v).strip())
        return skills


class JobSource(models.Model):
    """Configured ATS board or public job feed source."""

    SOURCE_TYPES = [
        ("greenhouse", "Greenhouse ATS"),
        ("lever", "Lever ATS"),
        ("ashby", "Ashby ATS"),
        ("smartrecruiters", "SmartRecruiters ATS"),
        ("workable", "Workable ATS"),
        ("remotive", "Remotive Feed"),
        ("arbeitnow", "Arbeitnow Feed"),
        ("remoteok", "RemoteOK Feed"),
        ("hn_hiring", "HN Who's Hiring"),
        ("manual", "Manual Import"),
    ]

    name = models.CharField(max_length=160)
    source_type = models.CharField(max_length=32, choices=SOURCE_TYPES)
    identifier = models.CharField(
        max_length=255,
        help_text="ATS board slug (e.g. 'stripe'), feed query/tag, or URL",
    )
    website_url = models.URLField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=32, blank=True, default="never")
    last_error = models.TextField(blank=True, default="")
    jobs_found_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_type", "name"]
        unique_together = [("source_type", "identifier")]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_source_type_display()})"


class PipelineRun(models.Model):
    """Audit log for each ingestion pipeline run."""

    STATUS_CHOICES = [
        ("running", "Running"),
        ("completed", "Completed"),
        ("partial", "Partial Success"),
        ("failed", "Failed"),
    ]

    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="running")
    sources_checked = models.PositiveIntegerField(default=0)
    jobs_fetched = models.PositiveIntegerField(default=0)
    jobs_added = models.PositiveIntegerField(default=0)
    jobs_updated = models.PositiveIntegerField(default=0)
    jobs_filtered_out = models.PositiveIntegerField(default=0)
    summary_log = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"Run #{self.pk} ({self.status}) — +{self.jobs_added} jobs"


class Job(models.Model):
    """Normalized open software engineering job posting."""

    REMOTE_TYPES = [
        ("remote", "Remote"),
        ("hybrid", "Hybrid"),
        ("onsite", "On-site"),
        ("unknown", "Unspecified"),
    ]

    LOCATION_BUCKETS = [
        ("remote", "Remote"),
        ("portland", "Portland, OR"),
        ("sf_bay", "SF Bay Area"),
        ("other", "Other Location"),
    ]

    STATUS_CHOICES = [
        ("new", "New"),
        ("saved", "Saved"),
        ("tailored", "Tailored"),
        ("ready_to_apply", "Ready to Apply"),
        ("applied", "Applied"),
        ("interviewing", "Interviewing"),
        ("offer", "Offer"),
        ("rejected", "Rejected"),
        ("dismissed", "Dismissed"),
    ]

    ATS_TYPES = [
        ("greenhouse", "Greenhouse"),
        ("lever", "Lever"),
        ("ashby", "Ashby"),
        ("smartrecruiters", "SmartRecruiters"),
        ("workable", "Workable"),
        ("generic", "Generic Web Form"),
        ("unknown", "Unknown"),
    ]

    source = models.ForeignKey(
        JobSource, on_delete=models.SET_NULL, null=True, blank=True, related_name="jobs"
    )
    external_id = models.CharField(max_length=255, blank=True, default="")
    dedupe_key = models.CharField(max_length=320, unique=True)

    title = models.CharField(max_length=260)
    company = models.CharField(max_length=180)
    department = models.CharField(max_length=160, blank=True, default="")
    location = models.CharField(max_length=260, blank=True, default="")
    remote_type = models.CharField(max_length=16, choices=REMOTE_TYPES, default="unknown")
    location_bucket = models.CharField(
        max_length=16, choices=LOCATION_BUCKETS, default="other"
    )

    salary_min = models.PositiveIntegerField(null=True, blank=True)
    salary_max = models.PositiveIntegerField(null=True, blank=True)
    salary_currency = models.CharField(max_length=8, default="USD")
    salary_text = models.CharField(max_length=160, blank=True, default="")
    meets_salary_floor = models.BooleanField(null=True, blank=True)

    url = models.URLField(max_length=600)
    apply_url = models.URLField(max_length=600, blank=True, default="")
    ats_type = models.CharField(max_length=24, choices=ATS_TYPES, default="unknown")

    description_html = models.TextField(blank=True, default="")
    description_text = models.TextField(blank=True, default="")
    posted_at = models.DateTimeField(null=True, blank=True)
    fetched_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Matching & scoring fields
    fit_score = models.PositiveIntegerField(default=0)
    score_breakdown_json = models.JSONField(default=dict, blank=True)
    matched_keywords_json = models.JSONField(default=list, blank=True)
    missing_keywords_json = models.JSONField(default=list, blank=True)
    stack_tags_json = models.JSONField(default=list, blank=True)
    match_summary = models.CharField(max_length=400, blank=True, default="")
    is_relevant = models.BooleanField(default=True)

    # User workflow fields
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="new")
    notes = models.TextField(blank=True, default="")
    personal_note = models.CharField(
        max_length=400,
        blank=True,
        default="",
        help_text="Optional 1-line note used to open the cover letter (e.g. a product you use).",
    )
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-fit_score", "-posted_at", "-fetched_at"]
        indexes = [
            models.Index(fields=["status", "-fit_score"]),
            models.Index(fields=["location_bucket", "-fit_score"]),
            models.Index(fields=["is_relevant", "-fit_score"]),
        ]

    def __str__(self) -> str:
        return f"{self.title} @ {self.company} ({self.fit_score})"

    @property
    def active_packet(self) -> "TailoredPacket | None":
        return self.packets.filter(is_active=True).order_by("-version", "-created_at").first()

    @property
    def salary_display(self) -> str:
        if self.salary_text:
            return self.salary_text
        if self.salary_min and self.salary_max:
            if self.salary_min == self.salary_max:
                return f"${self.salary_min:,}"
            return f"${self.salary_min:,} – ${self.salary_max:,}"
        if self.salary_min:
            return f"${self.salary_min:,}+"
        if self.salary_max:
            return f"Up to ${self.salary_max:,}"
        return "Not disclosed"

    @property
    def fit_tier(self) -> str:
        if self.fit_score >= 78:
            return "strong"
        if self.fit_score >= 58:
            return "good"
        if self.fit_score >= 40:
            return "stretch"
        return "low"

    @property
    def effective_apply_url(self) -> str:
        return self.apply_url or self.url

    @property
    def is_fresh(self) -> bool:
        """Return True when the posting is 72 hours old or newer."""
        if not self.posted_at:
            return False
        return (timezone.now() - self.posted_at).total_seconds() <= 72 * 3600

    @property
    def posted_age_label(self) -> str:
        """Compact relative age label such as '6h ago', '2d ago', or '3w ago'."""
        if not self.posted_at:
            return ""
        delta_seconds = max(0, int((timezone.now() - self.posted_at).total_seconds()))
        hours = delta_seconds // 3600
        if hours < 1:
            return "just now"
        if hours < 24:
            return f"{hours}h ago"
        days = hours // 24
        if days < 14:
            return f"{days}d ago"
        weeks = days // 7
        if days < 60:
            return f"{weeks}w ago"
        months = days // 30
        return f"{months}mo ago"


class TailoredPacket(models.Model):
    """Generated tailored resume, cover letter, and draft application answers for a Job."""

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="packets")
    version = models.PositiveIntegerField(default=1)
    generator_mode = models.CharField(max_length=40, default="deterministic")
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    tailored_headline = models.CharField(max_length=260, blank=True, default="")
    tailored_summary = models.TextField(blank=True, default="")
    tailored_skills_json = models.JSONField(default=dict, blank=True)
    tailored_experience_json = models.JSONField(default=list, blank=True)
    tailored_projects_json = models.JSONField(default=list, blank=True)
    cover_letter_text = models.TextField(blank=True, default="")
    cover_letter_angle = models.CharField(max_length=24, blank=True, default="auto")
    cover_letter_sources_json = models.JSONField(default=list, blank=True)

    keyword_match_before = models.FloatField(default=0.0)
    keyword_match_after = models.FloatField(default=0.0)
    emphasized_keywords_json = models.JSONField(default=list, blank=True)
    form_answers_json = models.JSONField(default=list, blank=True)

    resume_pdf_path = models.CharField(max_length=500, blank=True, default="")
    cover_letter_pdf_path = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["-version", "-created_at"]

    def __str__(self) -> str:
        return f"Packet v{self.version} for {self.job.company} — {self.job.title}"


class ApplicationAttempt(models.Model):
    """Record of a Playwright human-in-the-loop pre-fill session."""

    MODE_CHOICES = [
        ("headed", "Interactive Headed Browser"),
        ("dry_run", "Headless Dry-Run Preview"),
    ]

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("prefilled_paused", "Pre-filled (Paused Before Submit)"),
        ("completed", "Submitted by User"),
        ("blocked_captcha", "Paused — Login/CAPTCHA Needed"),
        ("failed", "Failed"),
    ]

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="attempts")
    packet = models.ForeignKey(
        TailoredPacket, on_delete=models.SET_NULL, null=True, blank=True, related_name="attempts"
    )
    mode = models.CharField(max_length=16, choices=MODE_CHOICES, default="headed")
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="pending")
    target_url = models.URLField(max_length=600)

    filled_fields_json = models.JSONField(default=list, blank=True)
    missing_fields_json = models.JSONField(default=list, blank=True)
    screenshot_path = models.CharField(max_length=500, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Attempt #{self.pk} ({self.mode}: {self.status}) — {self.job}"


class BatchApplySession(models.Model):
    """Groups multiple selected jobs for batch tailoring and multi-tab Playwright pre-fill."""

    STATUS_CHOICES = [
        ("ready", "Ready to Review"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
    ]

    jobs = models.ManyToManyField(Job, related_name="batch_sessions")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="ready")
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Batch #{self.pk} ({self.jobs.count()} roles)"
