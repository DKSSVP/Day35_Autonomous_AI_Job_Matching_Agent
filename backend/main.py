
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
from pydantic import BaseModel, Field


# ==================================================
# 1. CONFIGURATION
# ==================================================

BASE_DIR = Path(__file__).resolve().parent.parent

FRONTEND_DIR = BASE_DIR / "frontend"
RESULTS_DIR = BASE_DIR / "results"
LOGS_DIR = BASE_DIR / "logs"

RESULTS_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR / ".env")

CONTEXT_API_KEY = os.getenv("CONTEXT_DEV_API_KEY")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")

HIMALAYAS_SEARCH_API = (
    "https://himalayas.app/jobs/api/search"
)

DEFAULT_SOURCE_URL = (
    "https://himalayas.app/jobs/countries/india"
)

CONTEXT_URL = (
    "https://api.context.dev/v1/web/crawl"
)

OPENROUTER_URL = (
    "https://openrouter.ai/api/v1/chat/completions"
)

OPENROUTER_MODEL = "openrouter/free"

MAX_DETAIL_PAGES = 5

MAX_DETAIL_CONTENT_LENGTH = 7000

MAX_TOTAL_DETAIL_CONTENT = 35000

DASHBOARD_URL = "http://127.0.0.1:8000"

REQUEST_TIMEOUT = 60


# ==================================================
# 2. LOGGING
# ==================================================

logging.basicConfig(
    filename=LOGS_DIR / "day35.log",
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger(__name__)


# ==================================================
# 3. PYDANTIC MODELS
# ==================================================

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

    source_url: str = DEFAULT_SOURCE_URL

    keywords: list[str] = Field(
        default_factory=lambda: ["AI Engineer"]
    )

    max_pages: int = Field(
        default=5,
        ge=1,
        le=MAX_DETAIL_PAGES,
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


# ==================================================
# 4. FASTAPI APPLICATION
# ==================================================

app = FastAPI(
    title="Day 35 - Autonomous Talent Scraping Agent",
    description=(
        "Himalayas job discovery using Context.dev, "
        "OpenRouter, and Pydantic validation."
    ),
    version="3.2.0",
)

app.mount(
    "/static",
    StaticFiles(directory=str(FRONTEND_DIR)),
    name="static",
)


@app.get("/", include_in_schema=False)
def dashboard():

    return FileResponse(
        FRONTEND_DIR / "index.html"
    )


@app.get("/api/health")
def health_check():

    return {
        "status": "healthy",
        "project": "Day 35 Autonomous Talent Scraping Agent",
        "context_dev_configured": bool(CONTEXT_API_KEY),
        "openrouter_configured": bool(OPENROUTER_API_KEY),
        "openrouter_model": OPENROUTER_MODEL,
        "himalayas_api": HIMALAYAS_SEARCH_API,
        "default_source_url": DEFAULT_SOURCE_URL,
    }


# ==================================================
# 5. HIMALAYAS JOB DISCOVERY
# ==================================================

def search_himalayas_jobs(
    role: str,
) -> tuple[list[dict], int]:

    params = {
        "q": role,
        "country": "IN",
        "page": 1,
    }

    headers = {
        "User-Agent": "Day35-Autonomous-Talent-Agent/3.2",
        "Accept": "application/json",
    }

    logger.info(
        "Searching Himalayas: role=%s country=IN",
        role,
    )

    response = requests.get(
        HIMALAYAS_SEARCH_API,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, dict):

        raise ValueError(
            "Himalayas returned an unexpected response."
        )

    jobs = data.get("jobs", [])

    if not isinstance(jobs, list):

        raise ValueError(
            "Himalayas response does not contain a valid jobs list."
        )

    total_count = int(
        data.get("totalCount", len(jobs))
    )

    logger.info(
        "Himalayas returned %s jobs on page 1; total=%s",
        len(jobs),
        total_count,
    )

    return jobs, total_count


# ==================================================
# 6. INDIA ELIGIBILITY FILTER
# ==================================================

def check_india_eligibility(
    job: dict,
) -> tuple[bool, str]:

    restrictions = job.get(
        "locationRestrictions"
    ) or []

    if not isinstance(restrictions, list):

        return (
            False,
            "Location restrictions are unavailable.",
        )

    normalized = [
        str(location).strip().casefold()
        for location in restrictions
    ]

    if "india" in normalized:

        if len(normalized) > 1:

            return (
                True,
                "Himalayas lists India among the permitted countries.",
            )

        return (
            True,
            "Himalayas lists India as the permitted country.",
        )

    return (
        False,
        "India is not listed in the permitted locations.",
    )


# ==================================================
# 7. JOB URL VALIDATION
# ==================================================

def validate_job_url(url: str) -> bool:

    try:

        parsed = urlparse(url)

        return (
            parsed.scheme == "https"
            and parsed.hostname == "himalayas.app"
            and parsed.path.startswith("/companies/")
            and "/jobs/" in parsed.path
        )

    except Exception:

        return False


# ==================================================
# 8. CONTEXT.DEV JOB PAGE SCRAPING
# ==================================================

def context_crawl_one_page(url: str) -> str:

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

    response.raise_for_status()

    data = response.json()

    content_parts = []

    for page in data.get("results", []):

        metadata = page.get("metadata") or {}

        if metadata.get("success") is False:
            continue

        markdown = page.get("markdown") or ""

        if isinstance(markdown, dict):

            markdown = markdown.get(
                "markdown",
                "",
            )

        if isinstance(markdown, str) and markdown.strip():

            actual_url = metadata.get("url") or url

            content_parts.append(
                f"SOURCE PAGE: {actual_url}\n{markdown}"
            )

    if not content_parts:

        raise ValueError(
            f"Context.dev returned no readable content for {url}."
        )

    return "\n\n".join(content_parts)


# ==================================================
# 9. OPENROUTER RESPONSE HELPERS
# ==================================================

def extract_openrouter_text(message: dict) -> str:

    content = message.get("content")

    if isinstance(content, str):

        return content.strip()

    if isinstance(content, list):

        text_parts = []

        for item in content:

            if isinstance(item, dict):

                if item.get("type") == "text":

                    text_parts.append(
                        item.get("text", "")
                    )

            elif isinstance(item, str):

                text_parts.append(item)

        return "\n".join(text_parts).strip()

    return ""


def remove_markdown_fences(text: str) -> str:

    text = text.strip()

    if text.startswith("```"):

        text = re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            text,
            flags=re.IGNORECASE,
        )

    return text.strip()


# ==================================================
# 10. OPENROUTER STRUCTURED EXTRACTION
# ==================================================

def extract_jobs_with_openrouter(
    eligible_job_pages: list[dict],
    role: str,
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

    # Keep the input compact to reduce token consumption.
    compact_pages = []

    for page in eligible_job_pages:

        compact_pages.append({

            "job_title": page.get("job_title"),

            "company": page.get("company"),

            "source_url": page.get("source_url"),

            "location_restrictions": (
                page.get("location_restrictions", [])
            ),

            "seniority": page.get("seniority", []),

            "employment_type": page.get("employment_type"),

            "categories": page.get("categories", []),

            "description_excerpt": (
                page.get("description_excerpt", "")[:500]
            ),

            "job_page_content": (
                page.get("markdown", "")[:MAX_DETAIL_CONTENT_LENGTH]
            ),

            "eligibility_reason": (
                page.get("eligibility_reason")
            ),

        })

    system_prompt = """
You are an enterprise IT recruitment data extraction assistant.

Extract structured vacancy information from the supplied job pages.

Return ONLY a valid JSON object in this exact structure:

{
  "jobs": [
    {
      "job_title": "AI Engineer",
      "company": "Example Company",
      "location": "India",
      "skills": ["Python", "Machine Learning"],
      "experience": "3 years",
      "job_description": "A concise summary of the job.",
      "source_url": "Exact supplied URL",
      "india_eligible": true,
      "eligibility_reason": "India is an accepted location."
    }
  ]
}

STRICT OUTPUT RULES:

1. Extract only genuine IT/software vacancies.
2. Never invent job information.
3. Use the exact supplied source_url.
4. Preserve the supplied company and job title.
5. India eligibility is already verified. Set it to true.
6. Use "Not specified" for missing text fields.
7. Use [] for missing skills.
8. Return no duplicate jobs.
9. Keep job_description concise, maximum 300 characters.
10. Return no more than 8 skills per vacancy.
11. Do not include Markdown or code fences.
12. Do not add explanations outside the JSON object.
13. Ensure every JSON string is properly closed.
14. Return all supplied vacancies in the jobs array.
15. Return compact JSON without unnecessary whitespace.
"""

    user_payload = {

        "target_industry": "IT / Software Development",

        "target_country": "India",

        "requested_role": role,

        "eligible_job_pages": compact_pages,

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
                    ensure_ascii=False,
                ),
            },

        ],

        "temperature": 0,

        "max_tokens": 6000,

        "stream": False,

    }

    logger.info(
        "Sending %s compact job records to OpenRouter.",
        len(compact_pages),
    )

    response = requests.post(
        OPENROUTER_URL,
        headers=headers,
        json=payload,
        timeout=180,
    )

    try:

        result = response.json()

    except ValueError:

        result = {}

    if not response.ok:

        error_info = result.get("error", {})

        if not isinstance(error_info, dict):
            error_info = {}

        provider_message = error_info.get(
            "message",
            response.text[:1000] or "No provider message.",
        )

        logger.error(
            "OpenRouter HTTP error: status=%s message=%s",
            response.status_code,
            provider_message,
        )

        if response.status_code == 429:

            raise HTTPException(
                status_code=429,
                detail=(
                    "OpenRouter rate limit or free quota reached. "
                    f"Provider message: {provider_message}"
                ),
            )

        raise RuntimeError(
            f"OpenRouter HTTP {response.status_code}: "
            f"{provider_message}"
        )

    choices = result.get("choices") or []

    if not choices:

        error_info = result.get("error", {})

        if isinstance(error_info, dict):

            provider_message = error_info.get(
                "message",
                "No provider message.",
            )

        else:

            provider_message = str(error_info)

        raise RuntimeError(
            "OpenRouter returned no choices. "
            f"Provider error: {provider_message}. "
            f"Response ID: {result.get('id', 'unknown')}."
        )

    choice = choices[0] or {}

    message = choice.get("message") or {}

    ai_text = extract_openrouter_text(message)

    if not ai_text:

        finish_reason = choice.get(
            "finish_reason",
            "not supplied",
        )

        logger.error(
            "OpenRouter returned empty content. "
            "Finish reason=%s response_id=%s",
            finish_reason,
            result.get("id"),
        )

        raise RuntimeError(
            "OpenRouter returned empty content. "
            f"Finish reason: {finish_reason}. "
            f"Response ID: {result.get('id', 'unknown')}."
        )

    ai_text = remove_markdown_fences(ai_text)

    # Parse the complete JSON response.
    try:

        parsed = json.loads(ai_text)

    except json.JSONDecodeError as error:

        finish_reason = choice.get(
            "finish_reason",
            "not supplied",
        )

        logger.error(
            "OpenRouter invalid JSON. "
            "Finish reason=%s content_length=%s "
            "response_id=%s ending=%s",
            finish_reason,
            len(ai_text),
            result.get("id"),
            ai_text[-500:],
        )

        if finish_reason == "length":

            raise RuntimeError(
                "OpenRouter truncated its output because the "
                "provider reached its token limit. "
                "Reduce the number of job detail pages and retry."
            ) from error

        raise RuntimeError(
            "OpenRouter returned incomplete or invalid JSON. "
            f"Finish reason: {finish_reason}. "
            f"JSON error: {error.msg} at character {error.pos}. "
            "Check logs/day35.log for response diagnostics."
        ) from error

    if not isinstance(parsed, dict):

        raise ValueError(
            "OpenRouter response must be a JSON object."
        )

    raw_jobs = parsed.get("jobs")

    if not isinstance(raw_jobs, list):

        raise ValueError(
            "OpenRouter response must contain a jobs array."
        )

    # Validate source URLs against approved job pages.
    approved_pages = {
        page["source_url"]: page
        for page in eligible_job_pages
    }

    validated_jobs = []

    seen_urls = set()

    for raw_job in raw_jobs:

        if not isinstance(raw_job, dict):
            continue

        source_url = raw_job.get("source_url")

        if source_url not in approved_pages:

            logger.warning(
                "Rejected unrecognized source URL from OpenRouter."
            )

            continue

        if source_url in seen_urls:
            continue

        approved = approved_pages[source_url]

        raw_job["india_eligible"] = True

        raw_job["eligibility_reason"] = (
            approved["eligibility_reason"]
        )

        validated_job = JobVacancy.model_validate(raw_job)

        validated_jobs.append(validated_job)

        seen_urls.add(source_url)

    logger.info(
        "OpenRouter extraction completed: %s vacancies validated.",
        len(validated_jobs),
    )

    return validated_jobs


# ==================================================
# 11. SAVE RESULTS
# ==================================================

def save_results(output: dict) -> Path:

    output_path = RESULTS_DIR / "job_vacancies.json"

    temporary_path = RESULTS_DIR / "job_vacancies.tmp"

    temporary_path.write_text(
        json.dumps(
            output,
            indent=4,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    temporary_path.replace(output_path)

    return output_path


# ==================================================
# 12. AUTONOMOUS TALENT SCRAPING LOOP
# ==================================================

@app.post(
    "/api/scrape-jobs",
    response_model=JobSearchResponse,
)
def scrape_jobs(request: JobSearchRequest):

    try:

        if not CONTEXT_API_KEY:

            raise HTTPException(
                status_code=500,
                detail="CONTEXT_DEV_API_KEY is missing in .env.",
            )

        if not OPENROUTER_API_KEY:

            raise HTTPException(
                status_code=500,
                detail="OPENROUTER_API_KEY is missing in .env.",
            )

        role = next(
            (
                keyword.strip()
                for keyword in request.keywords
                if keyword.strip()
            ),
            "AI Engineer",
        )

        logger.info(
            "Day 35 started: role=%s max_details=%s",
            role,
            request.max_pages,
        )

        # ------------------------------------------
        # STEP 1: HIMALAYAS JOB DISCOVERY
        # ------------------------------------------

        discovered_jobs, total_discovered = (
            search_himalayas_jobs(role)
        )

        # ------------------------------------------
        # STEP 2: INDIA ELIGIBILITY FILTER
        # ------------------------------------------

        india_eligible_jobs = []

        for job in discovered_jobs:

            eligible, reason = check_india_eligibility(job)

            if not eligible:
                continue

            guid = job.get("guid")

            application_link = job.get("applicationLink")

            source_url = guid or application_link

            if not source_url or not validate_job_url(source_url):

                logger.warning(
                    "Skipping invalid job URL: %s",
                    job.get("title"),
                )

                continue

            india_eligible_jobs.append({

                "job_title": job.get(
                    "title",
                    "Not specified",
                ),

                "company": job.get(
                    "companyName",
                    "Not specified",
                ),

                "source_url": source_url,

                "application_link": application_link,

                "location_restrictions": (
                    job.get("locationRestrictions") or []
                ),

                "seniority": job.get("seniority") or [],

                "employment_type": job.get(
                    "employmentType",
                    "Not specified",
                ),

                "categories": job.get("categories") or [],

                "salary": {

                    "minimum": job.get("minSalary"),

                    "maximum": job.get("maxSalary"),

                    "currency": job.get("currency"),

                    "period": job.get("salaryPeriod"),

                },

                "description_excerpt": job.get(
                    "excerpt",
                    "",
                ),

                "eligibility_reason": reason,

            })

        logger.info(
            "India-eligible jobs in API results: %s",
            len(india_eligible_jobs),
        )

        # ------------------------------------------
        # STEP 3: SELECT DETAIL PAGES
        # ------------------------------------------

        selected_jobs = india_eligible_jobs[
            :request.max_pages
        ]

        eligible_job_pages = []

        scraped_count = 0

        total_content_length = 0

        # ------------------------------------------
        # STEP 4: CONTEXT.DEV SCRAPING
        # ------------------------------------------

        for index, job in enumerate(
            selected_jobs,
            start=1,
        ):

            remaining = (
                MAX_TOTAL_DETAIL_CONTENT
                - total_content_length
            )

            if remaining <= 0:
                break

            try:

                markdown = context_crawl_one_page(
                    job["source_url"]
                )

                markdown = markdown[
                    :min(
                        MAX_DETAIL_CONTENT_LENGTH,
                        remaining,
                    )
                ]

                total_content_length += len(markdown)

                scraped_count += 1

                eligible_job_pages.append({

                    **job,

                    "markdown": markdown,

                })

                logger.info(
                    "Scraped job %s/%s: %s",
                    index,
                    len(selected_jobs),
                    job["job_title"],
                )

            except (
                requests.exceptions.RequestException,
                ValueError,
                RuntimeError,
            ) as error:

                logger.warning(
                    "Could not scrape %s: %s",
                    job["source_url"],
                    error,
                )

                continue

        # ------------------------------------------
        # STEP 5: OPENROUTER AI EXTRACTION
        # ------------------------------------------

        if eligible_job_pages:

            jobs = extract_jobs_with_openrouter(
                eligible_job_pages,
                role,
            )

        else:

            jobs = []

            logger.warning(
                "No eligible job details were scraped. "
                "OpenRouter request skipped."
            )

        # ------------------------------------------
        # STEP 6: BUILD RESPONSE
        # ------------------------------------------

        output = {

            "industry": "IT / Software Development",

            "target_country": "India",

            "source_url": DEFAULT_SOURCE_URL,

            "generated_at": datetime.now(
                timezone.utc
            ).isoformat(),

            "total_pages_scraped": scraped_count,

            "total_jobs_extracted": len(jobs),

            "total_india_eligible": len(jobs),

            "total_listing_pages_scraped": 1,

            "total_job_pages_scraped": scraped_count,

            "total_jobs_discovered": total_discovered,

            "jobs": [
                job.model_dump()
                for job in jobs
            ],

        }

        # ------------------------------------------
        # STEP 7: SAVE JSON RESULTS
        # ------------------------------------------

        save_results(output)

        logger.info(
            "Day 35 completed: discovered=%s "
            "India_candidates=%s scraped=%s extracted=%s",
            total_discovered,
            len(india_eligible_jobs),
            scraped_count,
            len(jobs),
        )

        return output

    except HTTPException:

        raise

    except requests.exceptions.Timeout:

        logger.exception(
            "External API timeout"
        )

        raise HTTPException(
            status_code=504,
            detail="An external API request timed out.",
        )

    except requests.exceptions.RequestException:

        logger.exception(
            "External API connection error"
        )

        raise HTTPException(
            status_code=502,
            detail="Unable to connect to an external API.",
        )

    except (ValueError, RuntimeError) as error:

        logger.exception(
            "Day 35 scraping failed"
        )

        raise HTTPException(
            status_code=502,
            detail=str(error),
        )

    except Exception:

        logger.exception(
            "Unexpected backend error"
        )

        raise HTTPException(
            status_code=500,
            detail="An unexpected backend error occurred.",
        )


# ==================================================
# 13. LOAD SAVED RESULTS
# ==================================================

@app.get("/api/results")
def get_saved_results():

    output_path = RESULTS_DIR / "job_vacancies.json"

    if not output_path.exists():

        raise HTTPException(
            status_code=404,
            detail="No saved job results found.",
        )

    return json.loads(
        output_path.read_text(
            encoding="utf-8"
        )
    )


# ==================================================
# 14. APPLICATION ENTRY POINT
# ==================================================

if __name__ == "__main__":

    import uvicorn

    print("=" * 55)

    print(
        "DAY 35 - AUTONOMOUS TALENT SCRAPING AGENT"
    )

    print("=" * 55)

    print("Starting FastAPI server...")

    print("Dashboard:", DASHBOARD_URL)

    threading.Timer(
        2.0,
        lambda: webbrowser.open(DASHBOARD_URL),
    ).start()

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        reload=False,
    )