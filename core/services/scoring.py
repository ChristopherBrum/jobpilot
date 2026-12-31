"""Deterministic job relevance filtering, salary/location parsing, and fit scoring."""
from __future__ import annotations

import html
import re
from typing import Any

# Canonical skill / keyword dictionary: display_name -> regex pattern
KEYWORD_PATTERNS: dict[str, str] = {
    "Ruby": r"\bruby\b",
    "Ruby on Rails": r"\b(?:ruby\s+on\s+rails|rails)\b",
    "Python": r"\bpython\b",
    "Django": r"\bdjango\b",
    "FastAPI": r"\bfastapi\b",
    "Flask": r"\bflask\b",
    "PostgreSQL": r"\b(?:postgresql|postgres|psql)\b",
    "MySQL": r"\bmysql\b",
    "SQL": r"\bsql\b",
    "Redis": r"\bredis\b",
    "Sidekiq": r"\bsidekiq\b",
    "Celery": r"\bcelery\b",
    "React": r"\breact(?:\.js|js)?\b",
    "Hotwire / Turbo": r"\b(?:hotwire|turbo|stimulus)\b",
    "TypeScript": r"\btypescript\b",
    "JavaScript": r"\bjavascript\b",
    "Next.js": r"\bnext\.?js\b",
    "Node.js": r"\bnode(?:\.js|js)?\b",
    "Express": r"\bexpress(?:\.js)?\b",
    "HTML/CSS": r"\b(?:html5?|css3?|tailwind)\b",
    "AWS": r"\b(?:aws|amazon web services|ec2|ecs|s3|rds|lambda|sqs|sns|iam)\b",
    "GCP": r"\b(?:gcp|google cloud)\b",
    "Azure": r"\bazure\b",
    "Docker": r"\bdocker\b",
    "Kubernetes": r"\b(?:kubernetes|k8s)\b",
    "Terraform": r"\bterraform\b",
    "CI/CD": r"\b(?:ci/cd|github actions|gitlab ci|circleci|buildkite)\b",
    "GraphQL": r"\bgraphql\b",
    "REST APIs": r"\b(?:rest(?:ful)?\s+apis?|rest\s+api)\b",
    "RSpec": r"\brspec\b",
    "pytest": r"\bpytest\b",
    "Git": r"\bgit\b",
    "Go": r"\b(?:golang|\bgo\s+(?:engineer|developer|services|backend))\b",
    "Java": r"\bjava\b",
    "Rust": r"\brust\b",
    "Kafka": r"\bkafka\b",
    "Elasticsearch": r"\b(?:elasticsearch|opensearch)\b",
    "Stripe": r"\bstripe\b",
    "Observability": r"\b(?:datadog|sentry|prometheus|grafana|opentelemetry)\b",
    "Linux": r"\blinux\b",
    "System Design": r"\b(?:system design|distributed systems|microservices|scalability)\b",
    "AI / LLMs": r"\b(?:llm|llms|openai|anthropic|gemini|rag|embeddings|langchain)\b",
    "AWS Certification": r"\baws\s+certif(?:ied|ication)\b",
    "Mentoring": r"\b(?:mentor(?:ing|ship)?|code review|teaching|pair programming)\b",
}

# Pre-compiled keyword regexes
_COMPILED_KEYWORDS = {
    name: re.compile(pattern, re.IGNORECASE) for name, pattern in KEYWORD_PATTERNS.items()
}

# High-value core stack labels surfaced cleanly on job cards
PRIMARY_STACK_TAGS = [
    "Ruby on Rails",
    "Ruby",
    "Python",
    "Django",
    "FastAPI",
    "React",
    "Hotwire / Turbo",
    "Next.js",
    "TypeScript",
    "Node.js",
    "PostgreSQL",
    "AWS",
    "Go",
    "Docker",
    "Kubernetes",
    "Redis",
    "GraphQL",
    "AI / LLMs",
]

# Software engineering relevance patterns
_INCLUDE_TITLE_RE = re.compile(
    r"\b("
    r"software\s+engineer|software\s+developer|swe\b|"
    r"backend\s+engineer|back-end\s+engineer|back\s+end\s+engineer|"
    r"full[- ]?stack\s+engineer|full[- ]?stack\s+developer|"
    r"frontend\s+engineer|front-end\s+engineer|front\s+end\s+engineer|"
    r"product\s+engineer|application\s+engineer|web\s+engineer|web\s+developer|"
    r"platform\s+engineer|api\s+engineer|systems\s+engineer|cloud\s+engineer|"
    r"founding\s+engineer|rails\s+engineer|rails\s+developer|"
    r"django\s+engineer|django\s+developer|python\s+engineer|python\s+developer|"
    r"node\.?js\s+engineer|typescript\s+engineer|ruby\s+engineer|ruby\s+developer|"
    r"developer\s*-\s*backend|engineer,\s*backend|engineer,\s*full"
    r")\b",
    re.IGNORECASE,
)

_EXCLUDE_TITLE_RE = re.compile(
    r"\b("
    r"engineering\s+manager|manager,?\s+engineering|director|vp\b|vice\s+president|head\s+of|"
    r"recruiter|talent|sales|account\s+executive|marketing|legal|counsel|finance|accountant|"
    r"designer|product\s+manager|program\s+manager|project\s+manager|customer\s+success|"
    r"customer\s+support|technical\s+writer|solutions?\s+architect|solutions?\s+engineer|"
    r"sales\s+engineer|field\s+engineer|it\s+support|it\s+systems|help\s+desk|qa\s+manual|mobile\s+qa|sdet\b|"
    r"intern\b|internship|co-op|ios|android|react\s+native|flutter|mobile\s+engineer|native\s+mobile|"
    r"embedded|firmware|hardware|mechanical|electrical|civil|security\s+analyst|"
    r"threat\s+intelligence|application\s+security|appsec|infosec|cybersecurity|security\s+engineer|"
    r"infrastructure\s+security|product\s+security|ai\s+security|enterprise\s+security|cloud\s+security|"
    r"detection\s+(?:and\s+response|engineering)|incident\s+response|red\s+team|blue\s+team|penetration|pentest|"
    r"cryptograph(?:y|er)|soc\s+analyst|vulnerability\s+research|"
    r"machine\s+learning|ml\s+platform|ml\s+engineer|deep\s+learning|computer\s+vision|nlp\s+engineer|"
    r"applied\s+research|research\s+scientist|research\s+engineer|cuda|gpu\b|kernel\b|compiler|"
    r"blockchain|solidity|smart\s+contract|protocol\s+engineer|robotics|autonomous|fpga|verilog|asic|"
    r"cloud\s+networking|storage\s+internals|audio\s+engineer|graphics\s+engineer|game\s+engine|"
    r"data\s+analyst|business\s+intelligence|data\s+scientist"
    r")\b|"
    r",\s*security\b|-\s*security\b|\bsecurity,\s*(?:privacy|product)\b",
    re.IGNORECASE,
)

_SENIOR_STRETCH_TITLE_RE = re.compile(
    r"\b(principal|distinguished|fellow|staff|chief\s+architect|enterprise\s+architect|solutions?\s+architect|sr\.?\s+staff|senior\s+staff)\b",
    re.IGNORECASE,
)

_YOE_REQ_RE = re.compile(
    r"(?:minimum(?:\s+of)?|at\s+least|requires?|requiring|with\s+at\s+least)?\s*"
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|—|to)\s*\d{1,2}\s*)?years?\s+(?:of\s+)?"
    r"(?:(?:professional|relevant|industry|hands[- ]?on|production|practical|software|engineering|"
    r"development|backend|back-end|frontend|front-end|full[- ]?stack|web|technical|work|coding|"
    r"programming|building|related|experience|in|with)\s+){0,4}"
    r"experience\b",
    re.IGNORECASE,
)

_YOE_SKIP_CONTEXT_RE = re.compile(
    r"\b(nice\s+to\s+have|preferred|bonus|plus|desired|ideally|our\s+company|we\s+have|founded|for\s+the\s+past|over\s+the\s+last|serving|combined)\b",
    re.IGNORECASE,
)


_YOE_LEAD_RE = re.compile(
    r"\b(?:looking\s+for|minimum(?:\s+of)?|at\s+least|requires?|requiring|must\s+have|need(?:s)?|bring(?:s|ing)?)\s+"
    r"(\d{1,2})\s*(?:\+|plus)\s*years?\b",
    re.IGNORECASE,
)


def extract_required_yoe(description: str) -> int | None:
    """Extract the highest explicit minimum years-of-experience requirement from a JD (ignoring company history & nice-to-haves)."""
    text = description or ""
    if not text:
        return None
    hits: list[int] = []
    for regex in (_YOE_REQ_RE, _YOE_LEAD_RE):
        for m in regex.finditer(text):
            yrs = int(m.group(1))
            if not (1 <= yrs <= 20):
                continue
            before_ctx = text[max(0, m.start() - 60) : m.start()]
            after_ctx = text[m.end() : min(len(text), m.end() + 25)]
            if _YOE_SKIP_CONTEXT_RE.search(before_ctx) or re.search(r"^\s*\(?\s*(?:preferred|is\s+a\s+plus|bonus)", after_ctx, re.IGNORECASE):
                continue
            # Avoid matching non-experience ages/funding/tenure like "minimum 18 years old" or "requires 2 years notice"
            if regex is _YOE_LEAD_RE and re.search(r"^\s*(?:old|of\s+age|notice|term|warranty|degree)\b", after_ctx, re.IGNORECASE):
                continue
            hits.append(yrs)
    return max(hits) if hits else None


def is_seniority_fit(title: str, description: str = "", profile_years: float = 3.0) -> tuple[bool, int | None]:
    """Return (fits_seniority, required_yoe) tailored to candidate's years_experience."""
    req_yoe = extract_required_yoe(description)
    years = float(profile_years or 3.0)
    # Exclude Staff/Principal/Distinguished/Fellow titles when candidate has < 6 years of experience
    if years < 6.0 and _SENIOR_STRETCH_TITLE_RE.search(title or ""):
        return False, req_yoe
    # Exclude roles explicitly demanding more than candidate_years + 3 (e.g., 7+ YoE for 3.0 YoE profile)
    if req_yoe is not None and req_yoe > (years + 3.0):
        return False, req_yoe
    return True, req_yoe


def strip_html(raw: str) -> str:
    """Convert HTML job descriptions to clean, readable plain text."""
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<li[^>]*>", "• ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_software_engineering_role(title: str) -> bool:
    """Return True if the posting title looks like an IC software engineering role."""
    if not title:
        return False
    if _EXCLUDE_TITLE_RE.search(title):
        return False
    return bool(_INCLUDE_TITLE_RE.search(title))


def detect_ats_type(url: str) -> str:
    """Infer ATS provider from job/application URL."""
    u = (url or "").lower()
    if "greenhouse.io" in u or "gh_jid=" in u:
        return "greenhouse"
    if "lever.co" in u:
        return "lever"
    if "ashbyhq.com" in u:
        return "ashby"
    if "smartrecruiters.com" in u:
        return "smartrecruiters"
    if "workable.com" in u:
        return "workable"
    if u.startswith("http"):
        return "generic"
    return "unknown"


def parse_salary(text: str, title: str = "") -> dict[str, Any]:
    """Extract USD annual salary range from job text/title when available."""
    combined = f"{title}\n{text or ''}"
    # Prioritize lines containing compensation/salary/pay/base cues
    candidates: list[tuple[int, int, str]] = []

    range_re = re.compile(
        r"\$\s*(\d{2,3}(?:,\d{3})|\d{3})\s*(k|K)?\s*(?:-|–|—|to)\s*\$?\s*(\d{2,3}(?:,\d{3})|\d{3})\s*(k|K)?",
    )
    for m in range_re.finditer(combined):
        raw_lo, k_lo, raw_hi, k_hi = m.groups()
        lo = _parse_dollar(raw_lo, k_lo or (k_hi if len(raw_lo) <= 3 and "," not in raw_lo else ""))
        hi = _parse_dollar(raw_hi, k_hi or (k_lo if len(raw_hi) <= 3 and "," not in raw_hi else ""))
        if not (lo and hi):
            continue
        if lo > hi:
            lo, hi = hi, lo
        # Filter out non-salary amounts (stipends, sign-on bonuses, funding rounds, equity grants)
        before_ctx = combined[max(0, m.start() - 28) : m.start()].lower()
        after_ctx = combined[m.end() : min(len(combined), m.end() + 24)].lower()
        if any(bad in after_ctx[:14] for bad in ("million", "billion")) or any(
            bad in before_ctx for bad in ("series ", "raised ", "stipend", "sign-on", "signing bonus", "relocation")
        ):
            continue
        if re.match(r"^\s*(?:in\s+)?(?:equity|rsu|rsus|options|bonus|stipend)\b", after_ctx):
            continue
        if 45_000 <= lo <= 650_000 and 55_000 <= hi <= 900_000:
            formatted = f"${lo:,} – ${hi:,}"
            candidates.append((lo, hi, formatted))

    if candidates:
        # Pick the candidate closest to realistic SWE comp (prefer ranges mentioning salary/base/pay)
        lo, hi, formatted = max(candidates, key=lambda c: c[1])
        return {"min": lo, "max": hi, "currency": "USD", "text": formatted}

    # Check single salary figures explicitly tied to salary/compensation
    single_re = re.compile(
        r"(?:base\s+salary|salary|compensation|pay)\s*(?:is|of|:|up\s+to)?\s*\$\s*(\d{2,3}(?:,\d{3})|\d{3})\s*(k|K)?",
        re.IGNORECASE,
    )
    m = single_re.search(combined)
    if m:
        val = _parse_dollar(m.group(1), m.group(2) or "")
        if val and 55_000 <= val <= 650_000:
            return {"min": val, "max": val, "currency": "USD", "text": f"${val:,}"}

    return {"min": None, "max": None, "currency": "USD", "text": ""}


def _parse_dollar(num_str: str, k_flag: str) -> int | None:
    try:
        clean = num_str.replace(",", "")
        val = int(clean)
        if k_flag:
            val *= 1000
        elif val < 1000:
            return None
        return val
    except ValueError:
        return None


_US_ALLOW_RE = re.compile(
    r"\b("
    r"u\.?s\.?a?\.?|united\s+states|north\s+america|americas|"
    r"worldwide|global|anywhere(?:\s+in\s+the\s+world)?|"
    r"remote\s*-\s*us|us\s+remote|us\s+only|pacific\s+time|eastern\s+time|central\s+time|mountain\s+time|"
    r"portland|beaverton|oregon|san\s+francisco|sf\b|bay\s+area|palo\s+alto|mountain\s+view|"
    r"sunnyvale|menlo\s+park|redwood\s+city|san\s+mateo|oakland|berkeley|san\s+jose|santa\s+clara|"
    r"cupertino|emeryville|california|new\s+york|nyc\b|brooklyn|manhattan|seattle|bellevue|"
    r"washington|chicago|illinois|austin|dallas|houston|texas|denver|boulder|colorado|"
    r"boston|cambridge,?\s*ma|massachusetts|atlanta|georgia|miami|florida|los\s+angeles|"
    r"santa\s+monica|san\s+diego|irvine|phoenix|arizona|salt\s+lake|utah|minneapolis|"
    r"minnesota|philadelphia|pennsylvania|pittsburgh|detroit|michigan|nashville|tennessee|"
    r"raleigh|durham|charlotte|north\s+carolina|dc\b|d\.c\.|virginia|maryland|ohio|"
    r"wisconsin|indiana|missouri|nevada|las\s+vegas|new\s+jersey|connecticut"
    r")\b",
    re.IGNORECASE,
)

# Match common 2-letter US state suffixes like "Denver, CO" or "Austin, TX"
_US_STATE_CODE_RE = re.compile(
    r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b"
)

_NON_US_RE = re.compile(
    r"\b("
    r"european\s+union|european|europe|eu\b|emea|apac|latam|latin\s+america|"
    r"uk\b|u\.k\.|united\s+kingdom|england|scotland|wales|northern\s+ireland|britain|london|edinburgh|manchester|bristol|"
    r"ireland|dublin|cork|"
    r"canada|canadian|toronto|vancouver|montreal|ottawa|waterloo|calgary|edmonton|winnipeg|quebec|"
    r"germany|german|berlin|munich|hamburg|frankfurt|cologne|stuttgart|"
    r"france|french|paris|lyon|toulouse|marseille|"
    r"spain|spanish|madrid|barcelona|valencia|seville|"
    r"portugal|lisbon|porto|"
    r"italy|italian|milan|rome|turin|"
    r"netherlands|dutch|amsterdam|rotterdam|utrecht|"
    r"belgium|brussels|antwerp|"
    r"poland|polish|warsaw|krakow|wroclaw|gdansk|"
    r"romania|bucharest|cluj|"
    r"estonia|tallinn|latvia|riga|lithuania|vilnius|"
    r"czech|czechia|prague|brno|"
    r"hungary|budapest|austria|vienna|switzerland|zurich|geneva|basel|"
    r"sweden|stockholm|gothenburg|norway|oslo|denmark|copenhagen|finland|helsinki|"
    r"ukraine|kyiv|bulgaria|sofia|croatia|zagreb|serbia|belgrade|greece|athens|slovakia|bratislava|"
    r"israel|tel\s+aviv|jerusalem|haifa|turkey|istanbul|uae|dubai|abu\s+dhabi|"
    r"india|indian|bangalore|bengaluru|hyderabad|mumbai|pune|delhi|noida|gurgaon|chennai|"
    r"singapore|malaysia|kuala\s+lumpur|indonesia|jakarta|philippines|manila|vietnam|thailand|bangkok|"
    r"japan|tokyo|osaka|korea|seoul|china|beijing|shanghai|shenzhen|hong\s+kong|taiwan|taipei|"
    r"australia|sydney|melbourne|brisbane|perth|new\s+zealand|auckland|"
    r"brazil|brasil|s[aã]o\s+paulo|rio\s+de\s+janeiro|mexico|cdmx|mexico\s+city|argentina|buenos\s+aires|"
    r"colombia|bogota|medellin|chile|santiago|peru|lima|uruguay|montevideo|costa\s+rica|"
    r"south\s+africa|cape\s+town|johannesburg|nigeria|lagos|kenya|nairobi|egypt|cairo"
    r")\b|[£€]",
    re.IGNORECASE,
)

# Phrases inside a job description indicating the role is strictly non-US
_DESC_NON_US_ONLY_RE = re.compile(
    r"\b("
    r"must\s+(?:be\s+)?(?:located|reside|based|authorized\s+to\s+work)\s+in\s+(?:the\s+)?(?:uk|eu|europe|canada|germany|ireland|india|australia|emea|apac|latam)|"
    r"(?:eu|uk|emea|apac|canada|germany|ireland|india|latam)\s+only|"
    r"not\s+(?:eligible|open|hiring)\s+(?:in|for|from)\s+(?:the\s+)?(?:us|usa|united\s+states)"
    r")\b",
    re.IGNORECASE,
)


def is_us_eligible(location: str, title: str = "", description: str = "") -> bool:
    """Return True if the role is based in the US or remote and open to US applicants."""
    loc = (location or "").strip()
    ttl = (title or "").strip()
    desc_head = (description or "")[:1800]

    # Note: avoid matching bare English word "us" in prose — check structured location/title primarily
    has_us_loc = bool(_US_ALLOW_RE.search(loc) or _US_STATE_CODE_RE.search(loc))
    has_us_title = bool(re.search(r"\b(us|usa|united\s+states|north\s+america|americas|global|worldwide)\b", ttl, re.IGNORECASE))
    has_non_us_loc = bool(_NON_US_RE.search(loc))
    has_non_us_title = bool(_NON_US_RE.search(ttl))

    # Avoid false positive on "US" inside "Remote, Poland" or "Status" (word boundaries already prevent Status)
    # 1. Explicit US allowance in location always wins (e.g., "Remote, Canada; Remote, United States", "Remote (Americas & Europe)")
    if has_us_loc:
        return True

    # 2. Explicit non-US location or country-suffixed title without US allowance -> reject
    if has_non_us_loc or has_non_us_title:
        if has_us_title:
            return True
        return False

    # 3. Description-level explicit non-US restriction (e.g., "must reside in Canada", "EU only", "£40k-£60k")
    if _DESC_NON_US_ONLY_RE.search(desc_head):
        return False

    # 4. If location mentions non-US currency only (e.g., "£40k–£60k" or "€80k")
    if re.search(r"[£€]\s*\d", ttl) and "$" not in ttl:
        return False

    # 5. Bare "Remote" / "Hybrid" / "Onsite" / "N/A" / empty — check description for explicit US cues
    #    If description explicitly names a non-US country restriction, we already rejected in #3.
    #    If it's from a US-based company board with USD salary or bare Remote/N/A, keep it.
    if re.search(r"\b(100%\s+us\s+remote|us\s+remote|remote\s*\(?us|united\s+states|usa\b)", desc_head, re.IGNORECASE):
        return True

    # Reject completely ambiguous onsite-only postings with non-USD clues or foreign headquarters text
    if re.search(r"\b(london|berlin|dublin|toronto|vancouver|sydney|bangalore|tel\s+aviv|amsterdam|paris|barcelona|madrid)\b", desc_head[:400], re.IGNORECASE):
        if not re.search(r"\b(united\s+states|usa\b|us\b|san\s+francisco|new\s+york|seattle|austin|portland|chicago|denver|boston)\b", desc_head[:600], re.IGNORECASE):
            return False

    return True


def classify_location(location: str, description: str = "", title: str = "") -> tuple[str, str]:
    """Return (remote_type, location_bucket) from a posting's location and text."""
    loc = (location or "").strip()
    loc_low = loc.lower()
    desc_head = (description or "")[:900].lower()

    us_ok = is_us_eligible(loc, title=title, description=description)

    is_hybrid = "hybrid" in loc_low
    is_remote = bool(re.search(r"\b(remote|anywhere|distributed|work from home|wfh)\b", loc_low))
    if not is_remote and not is_hybrid and re.search(r"\b(fully remote|100% remote|100% us remote|remote[- ]first)\b", desc_head):
        is_remote = True

    is_portland = bool(
        re.search(r"\b(portland|beaverton|lake oswego|hillsboro|tigard|oregon)\b", loc_low)
        or re.search(r",\s*OR\b", loc)
    )
    is_sf_bay = bool(
        re.search(
            r"\b(san francisco|sf\b|bay area|palo alto|mountain view|sunnyvale|menlo park|redwood city|san mateo|oakland|berkeley|san jose|santa clara|cupertino|emeryville)\b",
            loc_low,
        )
    )

    if is_remote:
        remote_type = "remote"
    elif is_hybrid:
        remote_type = "hybrid"
    elif loc:
        remote_type = "onsite"
    else:
        remote_type = "unknown"

    if is_portland:
        bucket = "portland"
    elif is_remote and us_ok:
        bucket = "remote"
    elif is_sf_bay:
        bucket = "sf_bay"
    else:
        bucket = "other"

    return remote_type, bucket


def extract_keywords(text: str) -> list[str]:
    """Extract canonical technical keywords from a job description."""
    if not text:
        return []
    found: list[str] = []
    for label, pattern in _COMPILED_KEYWORDS.items():
        if pattern.search(text):
            found.append(label)
    return found


_LOCATION_ALIASES: dict[str, tuple[str, ...]] = {
    "sf bay area": ("san francisco", "sf", "bay area", "palo alto", "mountain view", "sunnyvale", "menlo park", "redwood city", "san mateo", "oakland", "berkeley", "san jose", "santa clara", "cupertino", "emeryville"),
    "san francisco bay area": ("san francisco", "sf", "bay area", "palo alto", "mountain view", "sunnyvale", "menlo park", "redwood city", "san mateo", "oakland", "berkeley", "san jose", "santa clara", "cupertino", "emeryville"),
    "nyc": ("new york", "nyc", "brooklyn", "manhattan"),
    "new york city": ("new york", "nyc", "brooklyn", "manhattan"),
    "portland": ("portland", "beaverton", "lake oswego", "hillsboro", "tigard", "oregon"),
    "la": ("los angeles", "santa monica", "culver city", "venice", "pasadena"),
    "dc": ("washington, dc", "washington dc", "arlington", "alexandria"),
}


def _match_location_targets(location: str, targets: list[Any] | None) -> str:
    """Return the first configured target label matching `location`, or empty string."""
    loc_low = (location or "").strip().lower()
    if not loc_low or not targets:
        return ""
    for raw in targets:
        label = str(raw).strip()
        low = label.lower()
        if not label or "remote" in low:
            continue
        tokens: list[str] = [low]
        city_part = low.split(",")[0].strip()
        if city_part and len(city_part) >= 2:
            tokens.append(city_part)
        for alias_key, alias_vals in _LOCATION_ALIASES.items():
            if alias_key in low:
                tokens.extend(alias_vals)
        for tok in tokens:
            if tok and re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", loc_low):
                return label
    return ""


def score_job_against_profile(job_data: dict[str, Any], profile: Any | None) -> dict[str, Any]:
    """Score a normalized job posting against CandidateProfile preferences.

    Returns dict with:
      fit_score (0-100), score_breakdown, matched_keywords, missing_keywords,
      stack_tags, match_summary, meets_salary_floor, remote_type, location_bucket, is_relevant
    """
    title = str(job_data.get("title") or "")
    location = str(job_data.get("location") or "")
    description = str(job_data.get("description_text") or "")
    combined = f"{title}\n{description}"

    min_salary = int(getattr(profile, "min_salary", 0) or 0)
    salary_min = job_data.get("salary_min")
    salary_max = job_data.get("salary_max")

    # Build normalized candidate skill set from profile
    candidate_skills = set()
    if profile:
        for s in profile.all_skills_flat():
            candidate_skills.add(s.lower())
        for s in (profile.target_stacks or []):
            candidate_skills.add(str(s).lower())
        # Also detect canonical keywords inside raw profile text/summary/experience
        profile_blob = " ".join([
            str(profile.headline or ""),
            str(profile.summary or ""),
            str(profile.raw_resume_text or ""),
            str(profile.experience_json or ""),
            str(profile.projects_json or ""),
            str(profile.certifications_json or ""),
        ])
        for kw in extract_keywords(profile_blob):
            candidate_skills.add(kw.lower())

    # Extract job keywords
    job_keywords = extract_keywords(combined)
    title_keywords = set(extract_keywords(title))

    matched: list[str] = []
    missing: list[str] = []
    for kw in job_keywords:
        kw_low = kw.lower()
        is_hit = kw_low in candidate_skills or any(
            kw_low in cs or (len(cs) > 3 and cs in kw_low) for cs in candidate_skills
        )
        if is_hit:
            matched.append(kw)
        else:
            missing.append(kw)

    # Stack tags (top primary technologies mentioned in JD)
    stack_tags = [tag for tag in PRIMARY_STACK_TAGS if tag in job_keywords][:6]

    # 1. Stack & keyword score (0–45), driven by active profile target_stacks / skills
    core_preferred: set[str] = set()
    if profile:
        for s in (profile.target_stacks or []):
            s_low = str(s).strip().lower()
            if s_low:
                core_preferred.add(s_low)
        if not core_preferred:
            core_preferred.update(s.lower() for s in profile.all_skills_flat()[:12])

    if job_keywords:
        ratio = len(matched) / len(job_keywords)
        stack_score = min(33.0, ratio * 36.0)
        # Bonus for matching core target stacks in JD or title
        core_hits = sum(1 for kw in matched if kw.lower() in core_preferred)
        stack_score += min(12.0, core_hits * 3.0)
        if core_preferred and any(kw.lower() in core_preferred for kw in title_keywords):
            stack_score += 4.0
        stack_score = int(round(min(45.0, stack_score)))
    else:
        stack_score = 18  # Unknown tech stack

    # 2. Location score (0–20), driven by profile preferred_locations & willing_to_relocate_to
    us_ok = is_us_eligible(location, title=title, description=description)
    remote_type, location_bucket = classify_location(location, description, title=title)
    prefer_remote = bool(getattr(profile, "prefer_remote", True)) if profile else True
    preferred_locs = list(getattr(profile, "preferred_locations", None) or []) if profile else []
    relocate_locs = list(getattr(profile, "willing_to_relocate_to", None) or []) if profile else []

    pref_hit = _match_location_targets(location, preferred_locs)
    reloc_hit = _match_location_targets(location, relocate_locs)
    loc_summary = ""
    if remote_type == "remote" and us_ok and prefer_remote:
        location_score = 20
        loc_summary = "Remote fit"
    elif pref_hit:
        location_score = 19 if remote_type == "hybrid" else 17
        loc_summary = f"Local {pref_hit}"
    elif remote_type == "remote" and us_ok:
        location_score = 18
        loc_summary = "Remote fit"
    elif reloc_hit:
        location_score = 14 if remote_type == "hybrid" else 12
        loc_summary = f"{reloc_hit} relocation"
    elif remote_type == "remote" and not us_ok:
        location_score = 3
    elif not preferred_locs and not relocate_locs and remote_type != "onsite":
        location_score = 12
    else:
        location_score = 5

    # 3. Seniority & YoE alignment (0–20), scaled to profile years_experience
    profile_years = float(getattr(profile, "years_experience", 3.0) or 3.0)
    target_seniority = list(getattr(profile, "target_seniority", None) or []) if profile else []
    default_seniority_note = str(target_seniority[0]).strip() if target_seniority else "Target level"
    seniority_ok, req_yoe = is_seniority_fit(title, description, profile_years)
    t_low = title.lower()
    if re.search(r"\b(staff|principal|distinguished|fellow)\b", t_low):
        if profile_years >= 7.0:
            seniority_score = 20
            seniority_note = "Staff/Principal fit"
        else:
            seniority_score = 4
            seniority_note = "Staff/Principal stretch"
    elif req_yoe is not None and req_yoe > (profile_years + 3.0):
        seniority_score = 2
        seniority_note = f"{req_yoe}+ YoE stretch"
    elif req_yoe is not None and req_yoe > (profile_years + 2.0):
        seniority_score = 8
        seniority_note = f"{req_yoe}+ YoE slight stretch"
    elif re.search(r"\b(lead|architect)\b", t_low):
        if profile_years >= 6.0:
            seniority_score = 18
            seniority_note = "Lead-level fit"
        else:
            seniority_score = 10
            seniority_note = "Lead-level stretch"
    elif re.search(r"\b(senior|sr\.?|iii|\b3\b)\b", t_low):
        if profile_years >= 4.0:
            seniority_score = 20
            seniority_note = "Senior fit"
        else:
            seniority_score = 15
            seniority_note = "Senior slight stretch"
    elif re.search(r"\b(junior|jr\.?|entry[- ]level|associate|new grad|swe\s*i\b|\bi\b)\b", t_low):
        seniority_score = 18 if profile_years <= 2.0 else 11
        seniority_note = "Junior / entry level"
    else:
        seniority_score = 20
        seniority_note = f"{req_yoe}+ YoE fit" if req_yoe is not None else default_seniority_note

    # 4. Salary floor fit (0–15)
    meets_floor: bool | None = None
    if min_salary and (salary_min or salary_max):
        hi = salary_max or salary_min or 0
        lo = salary_min or salary_max or 0
        if lo >= min_salary:
            salary_score = 15
            meets_floor = True
        elif hi >= min_salary:
            salary_score = 11
            meets_floor = True
        else:
            salary_score = 0
            meets_floor = False
    elif not min_salary and (salary_min or salary_max):
        salary_score = 12
        meets_floor = True
    else:
        salary_score = 8
        meets_floor = None

    total = max(0, min(100, stack_score + location_score + seniority_score + salary_score))

    # Build concise match summary
    parts: list[str] = []
    if matched:
        parts.append("Matches " + ", ".join(matched[:4]))
    if loc_summary:
        parts.append(loc_summary)
    if meets_floor is False:
        parts.append(f"Below ${min_salary:,} floor")
    elif meets_floor is True and min_salary:
        parts.append(f"Meets ${min_salary:,}+ floor")
    else:
        parts.append(seniority_note)

    return {
        "fit_score": total,
        "score_breakdown": {
            "stack": stack_score,
            "stack_max": 45,
            "location": location_score,
            "location_max": 20,
            "seniority": seniority_score,
            "seniority_max": 20,
            "salary": salary_score,
            "salary_max": 15,
            "required_yoe": req_yoe,
        },
        "matched_keywords": matched,
        "missing_keywords": missing[:15],
        "stack_tags": stack_tags,
        "match_summary": " · ".join(parts)[:390],
        "meets_salary_floor": meets_floor,
        "remote_type": remote_type,
        "location_bucket": location_bucket,
        "is_relevant": is_software_engineering_role(title) and us_ok and seniority_ok,
    }


def compute_keyword_coverage(text: str, target_keywords: list[str]) -> float:
    """Return percentage (0–100) of job target keywords present in candidate text."""
    if not target_keywords:
        return 100.0
    hits = 0
    for kw in target_keywords:
        pat = _COMPILED_KEYWORDS.get(kw)
        if pat:
            if pat.search(text):
                hits += 1
        elif kw.lower() in text.lower():
            hits += 1
    return round((hits / len(target_keywords)) * 100.0, 1)
