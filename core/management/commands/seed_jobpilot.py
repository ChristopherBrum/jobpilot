"""Seed a starter CandidateProfile (from data/my_profile.json if present, else demo profile) and public job sources."""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from core.models import CandidateProfile, JobSource

MASTER_PROFILE_DATA = {
    "full_name": "Jordan Rivera",
    "headline": "Full-Stack Software Engineer",
    "email": "jordan.rivera@example.com",
    "phone": "(555) 010-0199",
    "location": "Seattle, WA",
    "linkedin_url": "https://linkedin.com/in/your-profile",
    "github_url": "https://github.com/your-handle",
    "portfolio_url": "https://example.com",
    "secondary_portfolio_url": "",
    "secondary_portfolio_keywords": "",
    "work_authorization": "Authorized to work in the United States",
    "needs_sponsorship": False,
    "prefer_remote": True,
    "preferred_locations": ["Remote (US)", "Seattle, WA"],
    "willing_to_relocate_to": [],
    "min_salary": 130000,
    "years_experience": 3.0,
    "target_seniority": ["Mid-Level", "Software Engineer II", "Software Engineer III"],
    "target_stacks": [
        "Ruby on Rails",
        "Python",
        "Django",
        "TypeScript",
        "Node.js",
        "React",
        "PostgreSQL",
        "Redis",
        "AWS",
        "Docker",
        "GraphQL",
    ],
    "summary": (
        "Backend-leaning full-stack software engineer who builds and operates production web services "
        "with Ruby on Rails, Python, TypeScript, and PostgreSQL. Enjoys owning features from schema design "
        "through rollout, partnering closely with product teams, and keeping systems straightforward and reliable."
    ),
    "skills_json": {
        "Languages": ["Ruby", "Python", "TypeScript", "JavaScript", "SQL", "HTML/CSS"],
        "Backend & APIs": ["Ruby on Rails", "Django", "Node.js", "REST APIs", "GraphQL", "PostgreSQL", "Redis"],
        "Infrastructure": ["AWS", "Docker", "GitHub Actions", "CI/CD", "Datadog"],
        "Frontend": ["React", "Tailwind CSS", "Jest"],
    },
    "experience_json": [
        {
            "title": "Software Engineer II",
            "company": "Acme Corp",
            "subtitle": "Full-stack engineer building customer-facing web services and internal APIs",
            "location": "Remote",
            "dates": "Jan 2024 – Present",
            "bullets": [
                "Built and maintained REST and GraphQL APIs in Rails and PostgreSQL supporting core customer workflows.",
                "Improved background job reliability and added structured monitoring and deployment alerts.",
                "Partnered with product management to scope, ship, and iterate on new user-facing features in React and TypeScript.",
            ],
        },
        {
            "title": "Software Engineer",
            "company": "Northwind Labs",
            "subtitle": "Early-stage SaaS product team",
            "location": "Remote",
            "dates": "Jan 2022 – Dec 2023",
            "bullets": [
                "Developed full-stack features across Python, Django, PostgreSQL, and React.",
                "Wrote automated test suites and streamlined CI pipelines to reduce regressions.",
            ],
        },
    ],
    "projects_json": [
        {
            "name": "Example CLI & Dashboard",
            "tech": "Python, Django, PostgreSQL",
            "description": "Replace this with a real project you want highlighted on tailored resumes.",
        },
    ],
    "ai_workflow": "",
    "voice_and_interests": (
        "Add a short paragraph about your background, hobbies, interests, and writing tone here so "
        "cover letters and open-ended answers sound genuinely like you."
    ),
    "cover_letter_examples": "",
    "personal_hooks_json": [],
    "certifications_json": [],
    "education_json": [],
    "raw_resume_text": "",
    "common_answers_json": {
        "location_note": "Open to remote US roles.",
        "salary_floor": "$130,000 base minimum",
        "preferred_first_name": "Jordan",
        "country": "United States",
        "current_company": "Acme Corp",
        "current_title": "Software Engineer II",
        "previously_worked": "No",
        "willing_to_relocate": "No",
        "how_did_you_hear": "Company Careers Page",
        "non_compete": "",
        "start_date": "",
        "pronouns": "",
        "eeo_gender": "",
        "eeo_ethnicity": "",
        "eeo_veteran": "",
        "eeo_disability": "",
        "over_18": "Yes",
        "government_official": "No",
        "conflict_of_interest": "No",
        "ai_tools_usage": "",
        "custom_rules": {},
    },
    "is_placeholder": True,
}

DEFAULT_SOURCES = [
    # Curated public Greenhouse boards (strong Ruby/Rails, Python/Django, Node, React & remote US engineering mix)
    ("GitLab", "greenhouse", "gitlab", "https://about.gitlab.com/jobs/"),
    ("Gusto", "greenhouse", "gusto", "https://gusto.com/about/careers"),
    ("Stripe", "greenhouse", "stripe", "https://stripe.com/jobs"),
    ("Intercom", "greenhouse", "intercom", "https://www.intercom.com/careers"),
    ("Instacart", "greenhouse", "instacart", "https://instacart.careers/"),
    ("Discord", "greenhouse", "discord", "https://discord.com/careers"),
    ("Twilio", "greenhouse", "twilio", "https://www.twilio.com/en-us/company/jobs"),
    ("Cloudflare", "greenhouse", "cloudflare", "https://www.cloudflare.com/careers/"),
    ("Figma", "greenhouse", "figma", "https://www.figma.com/careers/"),
    ("Datadog", "greenhouse", "datadog", "https://careers.datadoghq.com/"),
    ("Coinbase", "greenhouse", "coinbase", "https://www.coinbase.com/careers"),
    ("Brex", "greenhouse", "brex", "https://www.brex.com/careers"),
    ("Airbnb", "greenhouse", "airbnb", "https://careers.airbnb.com/"),
    ("Airtable", "greenhouse", "airtable", "https://airtable.com/careers"),
    ("Anthropic", "greenhouse", "anthropic", "https://www.anthropic.com/careers"),
    ("Asana", "greenhouse", "asana", "https://asana.com/jobs"),
    ("Attentive", "greenhouse", "attentive", "https://www.attentive.com/careers"),
    ("Braze", "greenhouse", "braze", "https://www.braze.com/company/careers"),
    ("Calendly", "greenhouse", "calendly", "https://calendly.com/careers"),
    ("Carta", "greenhouse", "carta", "https://carta.com/careers/"),
    ("Chime", "greenhouse", "chime", "https://www.chime.com/careers/"),
    ("CircleCI", "greenhouse", "circleci", "https://circleci.com/careers/"),
    ("Cockroach Labs", "greenhouse", "cockroachlabs", "https://www.cockroachlabs.com/careers/"),
    ("DigitalOcean", "greenhouse", "digitalocean98", "https://www.digitalocean.com/careers"),
    ("Dremio", "greenhouse", "dremio", "https://www.dremio.com/careers/"),
    ("Dropbox", "greenhouse", "dropbox", "https://www.dropbox.com/jobs"),
    ("Duolingo", "greenhouse", "duolingo", "https://careers.duolingo.com/"),
    ("EarnIn", "greenhouse", "earnin", "https://www.earnin.com/careers"),
    ("Elastic", "greenhouse", "elastic", "https://www.elastic.co/about/careers"),
    ("Fastly", "greenhouse", "fastly", "https://www.fastly.com/about/careers"),
    ("Fivetran", "greenhouse", "fivetran", "https://www.fivetran.com/careers"),
    ("Flexport", "greenhouse", "flexport", "https://www.flexport.com/careers/"),
    ("Glean", "greenhouse", "gleanwork", "https://www.glean.com/careers"),
    ("Grafana Labs", "greenhouse", "grafanalabs", "https://grafana.com/about/careers/"),
    ("Greenhouse", "greenhouse", "greenhouse", "https://www.greenhouse.com/careers"),
    ("HackerRank", "greenhouse", "hackerrank", "https://www.hackerrank.com/careers/"),
    ("Honeycomb", "greenhouse", "honeycomb", "https://www.honeycomb.io/careers"),
    ("Klaviyo", "greenhouse", "klaviyo", "https://www.klaviyo.com/careers"),
    ("Lattice", "greenhouse", "lattice", "https://lattice.com/careers"),
    ("LaunchDarkly", "greenhouse", "launchdarkly", "https://launchdarkly.com/careers/"),
    ("Lyft", "greenhouse", "lyft", "https://www.lyft.com/careers"),
    ("Mercury", "greenhouse", "mercury", "https://mercury.com/jobs"),
    ("Miro", "greenhouse", "realtimeboardglobal", "https://miro.com/careers/"),
    ("MongoDB", "greenhouse", "mongodb", "https://www.mongodb.com/careers"),
    ("Netlify", "greenhouse", "netlify", "https://www.netlify.com/careers/"),
    ("New Relic", "greenhouse", "newrelic", "https://newrelic.com/about/careers"),
    ("Okta", "greenhouse", "okta", "https://www.okta.com/company/careers/"),
    ("Oscar Health", "greenhouse", "oscar", "https://www.hioscar.com/careers"),
    ("PagerDuty", "greenhouse", "pagerduty", "https://careers.pagerduty.com/"),
    ("Pendo", "greenhouse", "pendo", "https://www.pendo.io/careers/"),
    ("Pinterest", "greenhouse", "pinterest", "https://www.pinterestcareers.com/"),
    ("PlanetScale", "greenhouse", "planetscale", "https://planetscale.com/careers"),
    ("Qualtrics", "greenhouse", "qualtrics", "https://www.qualtrics.com/careers/"),
    ("Reddit", "greenhouse", "reddit", "https://www.redditinc.com/careers"),
    ("Robinhood", "greenhouse", "robinhood", "https://careers.robinhood.com/"),
    ("Rubrik", "greenhouse", "rubrik", "https://www.rubrik.com/company/careers"),
    ("Samsara", "greenhouse", "samsara", "https://www.samsara.com/company/careers/"),
    ("Scale AI", "greenhouse", "scaleai", "https://scale.com/careers"),
    ("Sourcegraph", "greenhouse", "sourcegraph91", "https://sourcegraph.com/jobs"),
    ("Squarespace", "greenhouse", "squarespace", "https://www.squarespace.com/careers"),
    ("Toast", "greenhouse", "toast", "https://careers.toasttab.com/"),
    ("Typeform", "greenhouse", "typeform", "https://www.typeform.com/careers/"),
    ("Upstart", "greenhouse", "upstart", "https://careers.upstart.com/"),
    ("Vercel", "greenhouse", "vercel", "https://vercel.com/careers"),
    # Curated public Ashby boards (modern startups & dev tools)
    ("Linear", "ashby", "linear", "https://linear.app/careers"),
    ("Supabase", "ashby", "supabase", "https://supabase.com/careers"),
    ("Notion", "ashby", "notion", "https://www.notion.so/careers"),
    ("Vanta", "ashby", "vanta", "https://www.vanta.com/company/careers"),
    ("Ramp", "ashby", "ramp", "https://ramp.com/careers"),
    ("Ashby", "ashby", "ashby", "https://www.ashbyhq.com/careers"),
    ("Clay", "ashby", "claylabs", "https://www.clay.com/careers"),
    ("Clerk", "ashby", "clerk", "https://clerk.com/careers"),
    ("Coder", "ashby", "coder", "https://coder.com/careers"),
    ("Cognition", "ashby", "cognition", "https://cognition.ai/careers"),
    ("Deepgram", "ashby", "deepgram", "https://deepgram.com/careers"),
    ("ElevenLabs", "ashby", "elevenlabs", "https://elevenlabs.io/careers"),
    ("Harvey", "ashby", "harvey", "https://www.harvey.ai/company#careers"),
    ("Hex", "ashby", "hex", "https://hex.tech/careers"),
    ("LangChain", "ashby", "langchain", "https://www.langchain.com/careers"),
    ("LiveKit", "ashby", "livekit", "https://livekit.io/careers"),
    ("Merge", "ashby", "merge", "https://www.merge.dev/careers"),
    ("Modal", "ashby", "modal", "https://modal.com/careers"),
    ("Neon", "ashby", "neon", "https://neon.tech/careers"),
    ("OpenAI", "ashby", "openai", "https://openai.com/careers"),
    ("Perplexity", "ashby", "perplexity", "https://www.perplexity.ai/hub/careers"),
    ("PostHog", "ashby", "posthog", "https://posthog.com/careers"),
    ("Railway", "ashby", "railway", "https://railway.app/careers"),
    ("Render", "ashby", "render", "https://render.com/careers"),
    ("Replit", "ashby", "replit", "https://replit.com/careers"),
    ("Resend", "ashby", "resend", "https://resend.com/careers"),
    ("Sentry", "ashby", "sentry", "https://sentry.io/careers/"),
    ("Sierra", "ashby", "sierra", "https://sierra.ai/careers"),
    ("Watershed", "ashby", "watershed", "https://watershed.com/careers"),
    ("Zapier", "ashby", "zapier", "https://zapier.com/jobs"),
    # Curated public Lever boards
    ("Match Group", "lever", "matchgroup", "https://mtch.com/careers"),
    ("Outreach", "lever", "outreach", "https://www.outreach.io/careers"),
    ("Ro", "lever", "ro", "https://ro.co/careers/"),
    ("Wealthfront", "lever", "wealthfront", "https://www.wealthfront.com/careers"),
    # Curated public SmartRecruiters boards (direct apply URLs, no API key)
    ("Canva", "smartrecruiters", "Canva", "https://www.lifeatcanva.com/"),
    ("Experian", "smartrecruiters", "Experian", "https://www.experian.com/careers/"),
    ("LinkedIn", "smartrecruiters", "LinkedIn3", "https://careers.linkedin.com/"),
    # Curated public Workable boards (direct apply URLs, no API key)
    ("Hugging Face", "workable", "huggingface", "https://huggingface.co/jobs"),
    # Public free job boards & feeds
    ("Remotive (Software Dev)", "remotive", "software-dev", "https://remotive.com/remote-jobs/software-dev"),
    ("Arbeitnow (Tech)", "arbeitnow", "all", "https://www.arbeitnow.com/"),
    ("RemoteOK (API)", "remoteok", "dev", "https://remoteok.com/"),
    ("HN Who's Hiring (Latest)", "hn_hiring", "latest", "https://news.ycombinator.com/"),
]

# Sources kept for reference but disabled by default (e.g. login/Cloudflare gates prevent direct pre-fill)
INACTIVE_BY_DEFAULT_TYPES = {"remoteok"}


class Command(BaseCommand):
    help = "Seed a CandidateProfile (from data/my_profile.json or --profile-file if present, else demo profile) and public job sources."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--update-profile",
            action="store_true",
            help="Overwrite the existing CandidateProfile with the loaded profile data.",
        )
        parser.add_argument(
            "--profile-file",
            type=str,
            default="",
            help="Optional path to a local profile JSON file (defaults to data/my_profile.json if present).",
        )

    def _load_profile_data(self, explicit_path: str) -> tuple[dict, str]:
        candidate_path = (
            Path(explicit_path)
            if explicit_path
            else Path(settings.DATA_DIR) / "my_profile.json"
        )
        if candidate_path.exists():
            loaded = json.loads(candidate_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                valid_fields = {f.name for f in CandidateProfile._meta.concrete_fields}
                filtered = {k: v for k, v in loaded.items() if k in valid_fields}
                return filtered, str(candidate_path)
        return dict(MASTER_PROFILE_DATA), "built-in demo profile"

    def handle(self, *args, **options) -> None:
        profile_data, source_label = self._load_profile_data(options.get("profile_file") or "")
        existing = CandidateProfile.get_active()
        if existing is None:
            CandidateProfile.objects.create(**profile_data)
            self.stdout.write(
                self.style.SUCCESS(f"Created CandidateProfile for {profile_data.get('full_name', 'Candidate')} (from {source_label}).")
            )
        elif options.get("update_profile"):
            for field, val in profile_data.items():
                setattr(existing, field, val)
            existing.save()
            self.stdout.write(
                self.style.SUCCESS(f"Updated existing CandidateProfile from {source_label}.")
            )
        else:
            self.stdout.write("CandidateProfile already exists — skipping (pass --update-profile to refresh).")

        created_count = 0
        for name, stype, ident, web in DEFAULT_SOURCES:
            default_active = stype not in INACTIVE_BY_DEFAULT_TYPES
            obj, created = JobSource.objects.get_or_create(
                source_type=stype,
                identifier=ident,
                defaults={"name": name, "website_url": web, "is_active": default_active},
            )
            if created:
                created_count += 1
            elif not default_active and obj.is_active:
                obj.is_active = False
                obj.save(update_fields=["is_active"])
        self.stdout.write(self.style.SUCCESS(f"Seeded {created_count} new job sources ({JobSource.objects.count()} total)."))
