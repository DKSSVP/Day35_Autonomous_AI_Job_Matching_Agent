import json
import logging
import os
import re
import threading
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl


# --------------------------------------------------
# 1. CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
RESULTS_DIR = BASE_DIR / "results"
LOGS_DIR = BASE_DIR / "logs"

RESULTS_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR / ".env")

CONTEXT_API_KEY = os.getenv("CONTEXT_DEV_API_KEY")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")

CONTEXT_URL = "https://api.context.dev/v1/web/crawl"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "openrouter/free"

DEFAULT_SOURCE_URL = (
    "https://himalayas.app/jobs/worldwide/machine-learning"
)

MAX_DETAIL_PAGES = 5
MAX_LISTING_CONTENT_LENGTH = 30000
MAX_DETAIL_CONTENT_PER_JOB = 12000
MAX_TOTAL_DETAIL_CONTENT = 50000

DASHBOARD_URL = "http://127.0.0.1:8000"


logging.basicConfig(
    filename=LOGS_DIR / "day35.log",
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger(__name__)


# --------------------------------------------------
# 2. PYDANTIC MODELS
# --------------------------------------------------

class JobVacancy(BaseModel):
    job_title: str
    company: str = "Not specified"
    location: str = "Not specified"
    skills: list[str] = Field(default_factory=list)
    experience: str = "Not specified"
    job_description: str = "Not specified"
    source_url: str
    india_eligible: bool = True
    eligibility_reason: str


class JobSearchRequest(BaseModel):
    source_url: HttpUrl = DEFAULT_SOURCE_URL

    keywords: list[str] = Field(
        default_factory=lambda: [
            "Machine Learning Engineer",
            "AI Engineer",
            "Software Engineer",
            "Python Developer",
            "Java Developer",
            "Full Stack Developer",
            "Backend Developer",
            "Frontend Developer",
        ]
    )

    max_pages: int = Field(
        default=5,
        ge=1,
        le=MAX_DETAIL_PAGES
    )


class JobSearchResponse(BaseModel):
    industry: str
    target_country: str
    source_url: str
    generated_at: str

    total_pages_scraped: int
    total_jobs_extracted: int
    total_india_eligible: int

    total_listing_pages_scraped: int
    total_job_pages_scraped: int
    total_jobs_discovered: int

    jobs: list[JobVacancy]


# --------------------------------------------------
# 3. FASTAPI APPLICATION
# --------------------------------------------------

app = FastAPI(
    title="Day 35 - Autonomous Talent Scraping Agent",
    description=(
        "Himalayas job discovery using Context.dev, "
        "OpenRouter, and Pydantic validation."
    ),
    version="2.0.0",
)

app.mount(
    "/static",
    StaticFiles(directory=str(FRONTEND_DIR)),
    name="static",
)


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "project": "Day 35 Autonomous Talent Scraping Agent",
        "context_dev_configured": bool(CONTEXT_API_KEY),
        "openrouter_configured": bool(OPENROUTER_API_KEY),
        "openrouter_model": OPENROUTER_MODEL,
        "default_source_url": DEFAULT_SOURCE_URL,
    }


# --------------------------------------------------
# 4. SOURCE URL VALIDATION
# --------------------------------------------------

def validate_himalayas_url(url: str) -> None:

    parsed = urlparse(url)

    if parsed.scheme != "https" or parsed.hostname not in {
        "himalayas.app",
        "www.himalayas.app",
    }:
        raise ValueError(
            "Only HTTPS Himalayas job URLs are accepted."
        )


# --------------------------------------------------
# 5. CONTEXT.DEV SCRAPING
# --------------------------------------------------

def context_crawl_one_page(url: str) -> tuple[str, set[str]]:

    if not CONTEXT_API_KEY:
        raise ValueError(
            "CONTEXT_DEV_API_KEY is missing in .env."
        )

    headers = {
        "Authorization": f"Bearer {CONTEXT_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "url": url,
        "maxPages": 1,
        "maxDepth": 1,
        "useMainContentOnly": True,
        "includeLinks": True,
    }

    response = requests.post(
        CONTEXT_URL,
        headers=headers,
        json=payload,
        timeout=180,
    )

    if not response.ok:
        logger.error(
            "Context.dev returned HTTP %s for %s",
            response.status_code,
            url,
        )

        raise RuntimeError(
            f"Context.dev request failed with HTTP "
            f"{response.status_code}."
        )

    data = response.json()

    content_parts = []
    found_urls = set()

    for page in data.get("results", []):

        metadata = page.get("metadata") or {}

        if metadata.get("success") is False:
            continue

        markdown = page.get("markdown") or ""

        if isinstance(markdown, dict):
            markdown = markdown.get("markdown", "")

        if not isinstance(markdown, str) or not markdown.strip():
            continue

        actual_page_url = metadata.get("url") or url

        content_parts.append(
            f"\nSOURCE PAGE: {actual_page_url}\n{markdown}"
        )

        found_urls.add(actual_page_url)

        links = re.findall(
            r"\]\((https?://[^)\s]+)\)",
            markdown
        )

        for linked_url in links:
            found_urls.add(linked_url.rstrip(".,;"))

    if not content_parts:
        raise ValueError(
            f"Context.dev returned no readable Markdown for {url}."
        )

    return "\n\n".join(content_parts), found_urls


def find_vacancy_urls(listing_markdown: str) -> list[str]:

    candidates = re.findall(
        r"\]\((https?://[^)\s]+)\)",
        listing_markdown
    )

    vacancies = []
    seen = set()

    for candidate in candidates:

        candidate = candidate.rstrip(".,;")
        parsed = urlparse(candidate)

        if parsed.scheme != "https":
            continue

        if parsed.hostname not in {
            "himalayas.app",
            "www.himalayas.app",
        }:
            continue

        if not re.fullmatch(
            r"/companies/[^/]+/jobs/[^/?#]+/?",
            parsed.path
        ):
            continue

        normalized = (
            f"https://himalayas.app"
            f"{parsed.path.rstrip('/')}"
        )

        if normalized not in seen:
            seen.add(normalized)
            vacancies.append(normalized)

    return vacancies


# --------------------------------------------------
# 6. INDIA ELIGIBILITY VERIFICATION
# --------------------------------------------------

def extract_location_requirements(markdown: str) -> str:

    match = re.search(
        r"(?:^|\n)#{2,4}\s*Location requirements\s*\n"
        r"(.*?)(?=\n#{2,4}\s|\Z)",
        markdown,
        flags=re.IGNORECASE | re.DOTALL,
    )

    return match.group(1).strip() if match else ""


def determine_india_eligibility(
    location_requirements: str
) -> tuple[bool, str]:

    text = re.sub(
        r"\bSuggest an edit\b",
        "",
        location_requirements,
        flags=re.IGNORECASE
    )

    text = re.sub(r"\s+", " ", text).strip()
    normalized = text.casefold()

    if not text:
        return (
            False,
            "India eligibility is not stated in the job's "
            "location requirements."
        )

    explicit_exclusions = (
        "not open to candidates from india",
        "india is not eligible",
        "excluding india",
        "excluding candidates from india",
        "unavailable in india",
    )

    if any(
        phrase in normalized
        for phrase in explicit_exclusions
    ):
        return False, text

    global_phrases = (
        "open to candidates from all countries",
        "candidates from all countries",
        "all countries",
        "worldwide",
        "global applicants",
        "globally",
    )

    if any(
        phrase in normalized
        for phrase in global_phrases
    ):
        return True, text

    india_patterns = (
        r"\bindia\b",
        r"\bindian applicants\b",
        r"\bcandidates based in india\b",
        r"\bapplicants based in india\b",
    )

    if any(
        re.search(pattern, normalized)
        for pattern in india_patterns
    ):

        restrictive_only = re.search(
            r"\b(?:only|exclusively)\b",
            normalized
        )

        if restrictive_only and not re.search(
            r"\b(?:india only|only india|india-based candidates only)\b",
            normalized,
        ):
            return False, text

        return True, text

    return False, text


# --------------------------------------------------
# 7. OPENROUTER STRUCTURED EXTRACTION
# --------------------------------------------------

def extract_jobs_with_openrouter(
    eligible_job_pages: list[dict],
    keywords: list[str]
) -> list[JobVacancy]:

    if not OPENROUTER_API_KEY:
        raise ValueError(
            "OPENROUTER_API_KEY is missing in .env."
        )

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "X-Title": "Day 35 Autonomous Talent Scraping Agent",
    }

    system_prompt = """
You are an IT recruitment data extraction assistant.

Extract structured vacancy records ONLY from the supplied
individual Himalayas job pages.

Return only a valid JSON object with a top-level jobs array.

Each job must contain:
job_title, company, location, skills, experience,
job_description, source_url, india_eligible,
eligibility_reason.

Rules:
1. Extract only genuine IT, software development, AI,
   data, or engineering vacancies.
2. Do not invent missing information.
3. Use the exact supplied vacancy URL as source_url.
4. The supplied location_requirements_verified field
   is authoritative for India eligibility.
5. Every supplied page has already passed India eligibility.
   Set india_eligible to true.
6. Do not treat generic remote as proof of eligibility.
7. Use Not specified for missing text fields.
8. Use an empty list when skills are unavailable.
9. Do not create duplicate records.
10. Return JSON only.
"""

    user_payload = {
        "target_industry": "IT / Software Development",
        "target_country": "India",
        "search_keywords": keywords,
        "eligible_job_pages": eligible_job_pages,
    }

    payload = {
        "model": OPENROUTER_MODEL,
        "messages": [
            {
                "role": "system",
                "content": system_prompt,
            },
            {
                "role": "user",
                "content": json.dumps(
                    user_payload,
                    ensure_ascii=False
                ),
            },
        ],
        "temperature": 0.1,
        "response_format": {
            "type": "json_object"
        },
    }

    response = requests.post(
        OPENROUTER_URL,
        headers=headers,
        json=payload,
        timeout=180,
    )

    if not response.ok:

        try:
            error_data = response.json()
        except ValueError:
            error_data = {}

        error_info = error_data.get("error", {})

        if not isinstance(error_info, dict):
            error_info = {}

        provider_message = error_info.get(
            "message",
            "No provider message supplied."
        )

        metadata = error_info.get("metadata", {})

        if not isinstance(metadata, dict):
            metadata = {}

        limit_source = metadata.get("limit_source")

        if response.status_code == 429:

            if limit_source == "openrouter_free_tier_daily":
                detail = (
                    "OpenRouter daily free-model request limit "
                    "has been reached. Wait for the quota to "
                    "reset and try again."
                )
            else:
                detail = (
                    "OpenRouter rate limit reached. "
                    f"Provider message: {provider_message}"
                )

            raise HTTPException(
                status_code=429,
                detail=detail
            )

        raise RuntimeError(
            f"OpenRouter request failed with HTTP "
            f"{response.status_code}: {provider_message}"
        )

    result = response.json()

    choices = result.get("choices") or []

    if not choices:
        raise ValueError(
            "OpenRouter returned no choices."
        )

    ai_text = (
        choices[0].get("message") or {}
    ).get("content")

    if not ai_text:
        raise ValueError(
            "OpenRouter returned empty content."
        )

    try:
        parsed = json.loads(ai_text)
    except json.JSONDecodeError as error:
        raise ValueError(
            "OpenRouter did not return valid JSON."
        ) from error

    raw_jobs = parsed.get("jobs")

    if not isinstance(raw_jobs, list):
        raise ValueError(
            "OpenRouter response must contain a jobs array."
        )

    approved_pages = {
        page["source_url"]: page
        for page in eligible_job_pages
    }

    jobs = []
    seen_urls = set()

    for raw_job in raw_jobs:

        if not isinstance(raw_job, dict):
            continue

        source_url = raw_job.get("source_url")

        if source_url not in approved_pages:
            continue

        if source_url in seen_urls:
            continue

        approved = approved_pages[source_url]

        raw_job["india_eligible"] = True

        raw_job["eligibility_reason"] = (
            approved["eligibility_reason"]
        )

        job = JobVacancy.model_validate(raw_job)

        jobs.append(job)
        seen_urls.add(source_url)

    return jobs


# --------------------------------------------------
# 8. SAVE RESULTS
# --------------------------------------------------

def save_results(output: dict) -> Path:

    output_path = RESULTS_DIR / "job_vacancies.json"
    temporary_path = RESULTS_DIR / "job_vacancies.tmp"

    temporary_path.write_text(
        json.dumps(
            output,
            indent=4,
            ensure_ascii=False
        ),
        encoding="utf-8",
    )

    temporary_path.replace(output_path)

    return output_path


# --------------------------------------------------
# 9. AUTONOMOUS TALENT SCRAPING LOOP
# --------------------------------------------------

@app.post(
    "/api/scrape-jobs",
    response_model=JobSearchResponse
)
def scrape_jobs(request: JobSearchRequest):

    try:

        source_url = str(request.source_url)

        validate_himalayas_url(source_url)

        parsed_source = urlparse(source_url)

        if (
            parsed_source.path.rstrip("/") == "/jobs"
            and not parsed_source.query
        ):
            source_url = DEFAULT_SOURCE_URL

        if not CONTEXT_API_KEY:
            raise HTTPException(
                status_code=500,
                detail="CONTEXT_DEV_API_KEY is missing in .env."
            )

        if not OPENROUTER_API_KEY:
            raise HTTPException(
                status_code=500,
                detail="OPENROUTER_API_KEY is missing in .env."
            )

        logger.info(
            "Day 35 run started: source=%s max_detail_pages=%s",
            source_url,
            request.max_pages,
        )

        # Step 1: Scrape the listing page.
        listing_markdown, listing_urls = (
            context_crawl_one_page(source_url)
        )

        listing_markdown = (
            listing_markdown[:MAX_LISTING_CONTENT_LENGTH]
        )

        # Step 2: Discover individual job URLs.
        vacancy_urls = find_vacancy_urls(
            listing_markdown
        )

        discovered_count = len(vacancy_urls)

        selected_urls = vacancy_urls[
            :request.max_pages
        ]

        # Step 3: Scrape individual job detail pages.
        scraped_job_pages = []
        eligible_job_pages = []

        total_detail_chars = 0

        for index, job_url in enumerate(
            selected_urls,
            start=1
        ):

            try:

                detail_markdown, _ = (
                    context_crawl_one_page(job_url)
                )

            except (
                RuntimeError,
                ValueError,
                requests.exceptions.RequestException
            ) as error:

                logger.warning(
                    "Could not scrape vacancy %s: %s",
                    job_url,
                    error,
                )

                continue

            detail_markdown = (
                detail_markdown[:MAX_DETAIL_CONTENT_PER_JOB]
            )

            remaining = (
                MAX_TOTAL_DETAIL_CONTENT
                - total_detail_chars
            )

            if remaining <= 0:
                break

            detail_markdown = detail_markdown[:remaining]

            total_detail_chars += len(detail_markdown)

            scraped_job_pages.append({
                "source_url": job_url,
                "markdown": detail_markdown,
            })

            location_requirements = (
                extract_location_requirements(
                    detail_markdown
                )
            )

            is_eligible, eligibility_reason = (
                determine_india_eligibility(
                    location_requirements
                )
            )

            if is_eligible:

                eligible_job_pages.append({
                    "source_url": job_url,
                    "location_requirements_verified": (
                        location_requirements
                    ),
                    "eligibility_reason": eligibility_reason,
                    "markdown": detail_markdown,
                })

            logger.info(
                "Vacancy %s/%s processed; India eligible=%s",
                index,
                len(selected_urls),
                is_eligible,
            )

        # Step 4: Extract only eligible vacancies with OpenRouter.
        if eligible_job_pages:

            jobs = extract_jobs_with_openrouter(
                eligible_job_pages,
                request.keywords
            )

        else:

            jobs = []

            logger.info(
                "No India-eligible pages found. "
                "OpenRouter request skipped."
            )

        # Step 5: Save JSON output.
        output = {
            "industry": "IT / Software Development",
            "target_country": "India",
            "source_url": source_url,
            "generated_at": datetime.now(
                timezone.utc
            ).isoformat(),

            "total_pages_scraped": (
                1 + len(scraped_job_pages)
            ),

            "total_jobs_extracted": len(jobs),
            "total_india_eligible": len(jobs),

            "total_listing_pages_scraped": 1,
            "total_job_pages_scraped": (
                len(scraped_job_pages)
            ),

            "total_jobs_discovered": discovered_count,

            "jobs": [
                job.model_dump()
                for job in jobs
            ],
        }

        save_results(output)

        logger.info(
            "Day 35 completed: discovered=%s scraped=%s eligible=%s",
            discovered_count,
            len(scraped_job_pages),
            len(jobs),
        )

        return output

    except HTTPException:
        raise

    except requests.exceptions.Timeout:

        logger.exception("External API timeout")

        raise HTTPException(
            status_code=504,
            detail="An external API request timed out."
        )

    except requests.exceptions.RequestException:

        logger.exception("External API connection error")

        raise HTTPException(
            status_code=502,
            detail="Unable to connect to an external API."
        )

    except (ValueError, RuntimeError) as error:

        logger.exception("Day 35 scraping failed")

        raise HTTPException(
            status_code=502,
            detail=str(error)
        )

    except Exception:

        logger.exception("Unexpected backend error")

        raise HTTPException(
            status_code=500,
            detail="An unexpected backend error occurred."
        )


# --------------------------------------------------
# 10. LOAD SAVED RESULTS
# --------------------------------------------------

@app.get("/api/results")
def get_saved_results():

    output_path = RESULTS_DIR / "job_vacancies.json"

    if not output_path.exists():
        raise HTTPException(
            status_code=404,
            detail="No saved job results found."
        )

    return json.loads(
        output_path.read_text(
            encoding="utf-8"
        )
    )


# --------------------------------------------------
# 11. APPLICATION ENTRY POINT
# --------------------------------------------------

if __name__ == "__main__":

    import uvicorn

    print("=" * 55)
    print("DAY 35 - AUTONOMOUS TALENT SCRAPING AGENT")
    print("=" * 55)

    print("Starting FastAPI server...")
    print("Dashboard:", DASHBOARD_URL)

    # Open the browser automatically after server startup.
    threading.Timer(
        2.0,
        lambda: webbrowser.open(DASHBOARD_URL)
    ).start()

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        reload=False,
    )