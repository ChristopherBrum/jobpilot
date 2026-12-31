"""Django forms for CandidateProfile, JobSource, and manual job import."""
from __future__ import annotations

import json
from django import forms

from core.models import CandidateProfile, JobSource


class CandidateProfileForm(forms.ModelForm):
    """Editable candidate profile with JSON editors for structured resume sections."""

    preferred_locations_text = forms.CharField(
        required=False,
        label="Preferred locations (comma-separated)",
        widget=forms.TextInput(attrs={"placeholder": "Remote (US), Austin, TX, Seattle, WA"}),
    )
    willing_to_relocate_text = forms.CharField(
        required=False,
        label="Willing to relocate to (comma-separated)",
        widget=forms.TextInput(attrs={"placeholder": "Denver, CO, Chicago, IL"}),
    )
    target_stacks_text = forms.CharField(
        required=False,
        label="Target stacks / keywords (comma-separated)",
        widget=forms.TextInput(attrs={"placeholder": "Python, TypeScript, Go, React, PostgreSQL, Docker"}),
    )
    skills_raw_json = forms.CharField(
        required=False,
        label="Skills by category (JSON)",
        widget=forms.Textarea(attrs={"rows": 8, "class": "mono-area"}),
    )
    experience_raw_json = forms.CharField(
        required=False,
        label="Experience entries (JSON)",
        widget=forms.Textarea(attrs={"rows": 14, "class": "mono-area"}),
    )
    projects_raw_json = forms.CharField(
        required=False,
        label="Projects (JSON)",
        widget=forms.Textarea(attrs={"rows": 6, "class": "mono-area"}),
    )
    certifications_text = forms.CharField(
        required=False,
        label="Certifications (one per line)",
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    education_raw_json = forms.CharField(
        required=False,
        label="Education (JSON)",
        widget=forms.Textarea(attrs={"rows": 5, "class": "mono-area"}),
    )

    # Playwright common application answers (stored in common_answers_json)
    ca_preferred_first_name = forms.CharField(
        required=False,
        label="Preferred First Name",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Chris"}),
    )
    ca_country = forms.CharField(
        required=False,
        label="Country (Phone & Residence)",
        widget=forms.TextInput(attrs={"placeholder": "United States"}),
    )
    ca_current_company = forms.CharField(
        required=False,
        label="Current / Most Recent Company",
        widget=forms.TextInput(attrs={"placeholder": "Acme Corp"}),
    )
    ca_current_title = forms.CharField(
        required=False,
        label="Current / Most Recent Title",
        widget=forms.TextInput(attrs={"placeholder": "Software Engineer III"}),
    )
    ca_previously_worked = forms.CharField(
        required=False,
        label="Previously Worked / Consulted Here?",
        widget=forms.TextInput(attrs={"placeholder": "No"}),
    )
    ca_non_compete = forms.CharField(
        required=False,
        label="Employment Agreements / Non-Compete? (optional — leave blank to review each time)",
        widget=forms.TextInput(attrs={"placeholder": "No"}),
    )
    ca_willing_to_relocate = forms.CharField(
        required=False,
        label="Willing to Relocate?",
        widget=forms.TextInput(attrs={"placeholder": "Yes"}),
    )
    ca_how_did_you_hear = forms.CharField(
        required=False,
        label="How Did You Hear About Us?",
        widget=forms.TextInput(attrs={"placeholder": "Company Careers Page"}),
    )
    ca_start_date = forms.CharField(
        required=False,
        label="Start Date / Availability (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Immediately / 2 weeks notice"}),
    )
    ca_pronouns = forms.CharField(
        required=False,
        label="Pronouns (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Leave blank to skip"}),
    )
    ca_eeo_gender = forms.CharField(
        required=False,
        label="EEO Gender (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Leave blank or e.g. Decline to self-identify"}),
    )
    ca_eeo_ethnicity = forms.CharField(
        required=False,
        label="EEO Race / Ethnicity (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Leave blank or e.g. Decline to self-identify"}),
    )
    ca_eeo_veteran = forms.CharField(
        required=False,
        label="EEO Veteran Status (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Leave blank or e.g. I don't wish to answer"}),
    )
    ca_eeo_disability = forms.CharField(
        required=False,
        label="EEO Disability Status (optional)",
        widget=forms.TextInput(attrs={"placeholder": "Leave blank or e.g. I do not want to answer"}),
    )
    ca_over_18 = forms.CharField(
        required=False,
        label="At least 18 years old?",
        widget=forms.TextInput(attrs={"placeholder": "Yes"}),
    )
    ca_government_official = forms.CharField(
        required=False,
        label="Government official / relative?",
        widget=forms.TextInput(attrs={"placeholder": "No"}),
    )
    ca_conflict_of_interest = forms.CharField(
        required=False,
        label="Conflict of interest / institutional referral?",
        widget=forms.TextInput(attrs={"placeholder": "No"}),
    )
    ca_ai_tools_usage = forms.CharField(
        required=False,
        label="How you use AI tools (survey dropdown)",
        widget=forms.TextInput(attrs={"placeholder": "I design or automate workflows with AI tools..."}),
    )
    personal_hooks_raw_json = forms.CharField(
        required=False,
        label="Deterministic personal hooks (optional JSON list)",
        widget=forms.Textarea(
            attrs={
                "rows": 5,
                "class": "mono-area",
                "placeholder": '[\n  {"domain": "trades", "pattern": "\\\\b(construction|hvac)\\\\b", "hook": "I worked in construction before software."}\n]',
            }
        ),
    )
    custom_rules_raw_json = forms.CharField(
        required=False,
        label="Saved Custom Q&A Rules (JSON: label phrase -> answer)",
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": "mono-area",
                "placeholder": '{\n  "GitHub username": "your-handle"\n}',
            }
        ),
    )

    class Meta:
        model = CandidateProfile
        fields = [
            "full_name",
            "headline",
            "email",
            "phone",
            "location",
            "linkedin_url",
            "github_url",
            "portfolio_url",
            "secondary_portfolio_url",
            "secondary_portfolio_keywords",
            "work_authorization",
            "needs_sponsorship",
            "prefer_remote",
            "min_salary",
            "years_experience",
            "summary",
            "ai_workflow",
            "voice_and_interests",
            "cover_letter_examples",
            "raw_resume_text",
            "is_placeholder",
        ]
        widgets = {
            "summary": forms.Textarea(attrs={"rows": 4}),
            "secondary_portfolio_url": forms.URLInput(
                attrs={"placeholder": "https://example.com/case-study (optional project link for matching roles)"}
            ),
            "secondary_portfolio_keywords": forms.TextInput(
                attrs={"placeholder": "websocket, distributed systems, real-time, infrastructure"}
            ),
            "ai_workflow": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Optional: 1 concise line on your agentic / AI-augmented coding workflow.",
                }
            ),
            "voice_and_interests": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "Background stories, hobbies/interests, personality, and tone cues for organic answers and cover letters.",
                }
            ),
            "cover_letter_examples": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": "Optional: paste 2 to 5 short excerpts from cover letters or intros you wrote yourself so AI matches your exact voice.",
                }
            ),
            "raw_resume_text": forms.Textarea(
                attrs={
                    "rows": 7,
                    "placeholder": "Optional: paste your plain-text resume here so keyword matching picks up every detail.",
                }
            ),
        }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        inst: CandidateProfile | None = kwargs.get("instance")
        if inst:
            self.fields["preferred_locations_text"].initial = ", ".join(inst.preferred_locations or [])
            self.fields["willing_to_relocate_text"].initial = ", ".join(inst.willing_to_relocate_to or [])
            self.fields["target_stacks_text"].initial = ", ".join(inst.target_stacks or [])
            self.fields["skills_raw_json"].initial = json.dumps(inst.skills_json or {}, indent=2)
            self.fields["experience_raw_json"].initial = json.dumps(inst.experience_json or [], indent=2)
            self.fields["projects_raw_json"].initial = json.dumps(inst.projects_json or [], indent=2)
            self.fields["certifications_text"].initial = "\n".join(inst.certifications_json or [])
            self.fields["education_raw_json"].initial = json.dumps(inst.education_json or [], indent=2)
            self.fields["personal_hooks_raw_json"].initial = json.dumps(inst.personal_hooks_json or [], indent=2)
            ca = inst.common_answers_json if isinstance(inst.common_answers_json, dict) else {}
            for key in (
                "preferred_first_name",
                "country",
                "current_company",
                "current_title",
                "previously_worked",
                "non_compete",
                "willing_to_relocate",
                "how_did_you_hear",
                "start_date",
                "pronouns",
                "eeo_gender",
                "eeo_ethnicity",
                "eeo_veteran",
                "eeo_disability",
                "over_18",
                "government_official",
                "conflict_of_interest",
                "ai_tools_usage",
            ):
                self.fields[f"ca_{key}"].initial = str(ca.get(key) or "")
            custom_rules = ca.get("custom_rules") if isinstance(ca.get("custom_rules"), dict) else {}
            self.fields["custom_rules_raw_json"].initial = json.dumps(custom_rules, indent=2)

    def _clean_json_field(self, key: str, expected_type: type):
        raw = (self.cleaned_data.get(key) or "").strip()
        if not raw:
            return expected_type()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise forms.ValidationError(f"Invalid JSON: {exc}") from exc
        if not isinstance(parsed, expected_type):
            raise forms.ValidationError(f"Expected a JSON {expected_type.__name__}.")
        return parsed

    def clean_skills_raw_json(self):
        return self._clean_json_field("skills_raw_json", dict)

    def clean_experience_raw_json(self):
        return self._clean_json_field("experience_raw_json", list)

    def clean_projects_raw_json(self):
        return self._clean_json_field("projects_raw_json", list)

    def clean_education_raw_json(self):
        return self._clean_json_field("education_raw_json", list)

    def clean_personal_hooks_raw_json(self):
        return self._clean_json_field("personal_hooks_raw_json", list)

    def clean_custom_rules_raw_json(self):
        return self._clean_json_field("custom_rules_raw_json", dict)

    def save(self, commit: bool = True) -> CandidateProfile:
        inst = super().save(commit=False)
        inst.preferred_locations = [s.strip() for s in self.cleaned_data["preferred_locations_text"].split(",") if s.strip()]
        inst.willing_to_relocate_to = [s.strip() for s in self.cleaned_data["willing_to_relocate_text"].split(",") if s.strip()]
        inst.target_stacks = [s.strip() for s in self.cleaned_data["target_stacks_text"].split(",") if s.strip()]
        inst.skills_json = self.cleaned_data["skills_raw_json"]
        inst.experience_json = self.cleaned_data["experience_raw_json"]
        inst.projects_json = self.cleaned_data["projects_raw_json"]
        inst.certifications_json = [ln.strip() for ln in self.cleaned_data["certifications_text"].splitlines() if ln.strip()]
        inst.education_json = self.cleaned_data["education_raw_json"]
        inst.personal_hooks_json = self.cleaned_data["personal_hooks_raw_json"]

        ca = dict(inst.common_answers_json) if isinstance(inst.common_answers_json, dict) else {}
        for key in (
            "preferred_first_name",
            "country",
            "current_company",
            "current_title",
            "previously_worked",
            "non_compete",
            "willing_to_relocate",
            "how_did_you_hear",
            "start_date",
            "pronouns",
            "eeo_gender",
            "eeo_ethnicity",
            "eeo_veteran",
            "eeo_disability",
            "over_18",
            "government_official",
            "conflict_of_interest",
            "ai_tools_usage",
        ):
            ca[key] = (self.cleaned_data.get(f"ca_{key}") or "").strip()
        ca["custom_rules"] = {
            str(k).strip(): str(v).strip()
            for k, v in (self.cleaned_data.get("custom_rules_raw_json") or {}).items()
            if str(k).strip()
        }
        inst.common_answers_json = ca

        if commit:
            inst.save()
        return inst


class JobSourceForm(forms.ModelForm):
    class Meta:
        model = JobSource
        fields = ["name", "source_type", "identifier", "website_url"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Basecamp or Gusto"}),
            "identifier": forms.TextInput(attrs={"placeholder": "ATS board slug (e.g. gusto) or category"}),
            "website_url": forms.URLInput(attrs={"placeholder": "https://company.com/careers"}),
        }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["source_type"].empty_label = "Select source type..."


class ManualJobImportForm(forms.Form):
    url = forms.URLField(
        required=False,
        label="Job posting URL",
        widget=forms.URLInput(attrs={"placeholder": "https://boards.greenhouse.io/company/jobs/123456"}),
    )
    title = forms.CharField(
        required=False,
        max_length=260,
        label="Job title (optional if URL can be auto-fetched)",
        widget=forms.TextInput(attrs={"placeholder": "Software Engineer — Backend (Rails / Python)"}),
    )
    company = forms.CharField(
        required=False,
        max_length=180,
        label="Company",
        widget=forms.TextInput(attrs={"placeholder": "Acme Corp"}),
    )
    location = forms.CharField(
        required=False,
        max_length=260,
        label="Location",
        widget=forms.TextInput(attrs={"placeholder": "Remote (US) or Austin, TX"}),
    )
    salary_text = forms.CharField(
        required=False,
        max_length=160,
        label="Salary range (optional)",
        widget=forms.TextInput(attrs={"placeholder": "$150,000 – $180,000"}),
    )
    description_text = forms.CharField(
        required=False,
        label="Job description (paste full JD for best keyword matching)",
        widget=forms.Textarea(attrs={"rows": 10, "placeholder": "Paste the role description, responsibilities, and requirements..."}),
    )
