
const API = {
  health: "/api/health",
  scrape: "/api/scrape-jobs",
  results: "/api/results"
};

const DEFAULT_SOURCE_URL =
  "https://himalayas.app/jobs/countries/india";

let latestResults = null;

const $ = (id) => document.getElementById(id);


function showMessage(message, type = "info") {
  const box = $("run-message");
  box.textContent = message;
  box.className = `run-message show ${type}`;
}


function setWorkflow(activeStep = -1, completed = false) {
  const ids = [
    "step-listing",
    "step-eligibility",
    "step-details",
    "step-ai"
  ];

  ids.forEach((id, index) => {
    const item = $(id);
    item.classList.remove("active", "done");

    const state = item.querySelector(".step-state");

    if (completed || index < activeStep) {
      item.classList.add("done");
      state.textContent = "Complete";
    } else if (index === activeStep) {
      item.classList.add("active");
      state.textContent = "In progress";
    } else {
      state.textContent = "Waiting";
    }
  });
}


async function checkHealth() {
  const pill = $("system-status");

  try {
    const response = await fetch(API.health);

    if (!response.ok) {
      throw new Error("Health endpoint unavailable");
    }

    const data = await response.json();

    const ready =
      data.context_dev_configured &&
      data.openrouter_configured;

    pill.classList.toggle("offline", !ready);

    pill.innerHTML = `
      <span class="status-dot"></span>
      <span>${ready ? "Services configured" : "API keys missing"}</span>
    `;

    pill.title =
      `Context.dev: ${data.context_dev_configured ? "configured" : "missing"} | ` +
      `OpenRouter: ${data.openrouter_configured ? "configured" : "missing"} | ` +
      `Model: ${data.openrouter_model || "not reported"}`;

  } catch (error) {
    pill.classList.add("offline");

    pill.innerHTML = `
      <span class="status-dot"></span>
      <span>Backend unavailable</span>
    `;

    pill.title = error.message;
  }
}


function updateStats(data) {
  $("stat-discovered").textContent =
    data.total_jobs_discovered ?? "—";

  $("stat-scraped").textContent =
    data.total_job_pages_scraped ?? 0;

  $("stat-eligible").textContent =
    data.total_india_eligible ?? "—";

  $("stat-extracted").textContent =
    data.total_jobs_extracted ?? (data.jobs || []).length;
}


function safeText(value, fallback = "Not specified") {
  if (
    value === null ||
    value === undefined ||
    String(value).trim() === ""
  ) {
    return fallback;
  }

  return String(value);
}


function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, char => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;"
  })[char]);
}


function renderJobs(data) {
  latestResults = data;

  const jobs = Array.isArray(data.jobs)
    ? data.jobs
    : [];

  $("result-count").textContent = jobs.length;

  $("export-results").disabled = jobs.length === 0;

  updateStats(data);

  const date = data.generated_at
    ? new Date(data.generated_at).toLocaleString()
    : "Saved results";

  $("results-meta").innerHTML = `
    <span class="meta-dot"></span>
    ${jobs.length} matching India-eligible vacancy record(s)
    · Updated ${escapeHtml(date)}
  `;

  $("empty-state").style.display =
    jobs.length ? "none" : "block";

  if (!jobs.length) {
    $("empty-state").querySelector("h3").textContent =
      "No matching vacancies found";

    $("empty-state").querySelector("p").textContent =
      "No discovered vacancy matched the requested job role and passed the India eligibility check.";
  }

  renderFilteredJobs();
}


function renderFilteredJobs() {
  if (!latestResults) return;

  const filter = $("filter-input")
    .value
    .trim()
    .toLowerCase();

  const jobs = (latestResults.jobs || []).filter(job => {
    const haystack = [
      job.job_title,
      job.company,
      job.location,
      job.experience,
      job.job_description,
      ...(job.skills || [])
    ].join(" ").toLowerCase();

    return haystack.includes(filter);
  });

  $("jobs-list").innerHTML = jobs.map(job => {
    const skills = (job.skills || [])
      .map(skill =>
        `<span class="skill-chip">${escapeHtml(skill)}</span>`
      )
      .join("");

    const url = safeText(job.source_url, "");

    const safeUrl =
      /^https:\/\/himalayas\.app\//i.test(url)
        ? url
        : "";

    return `
      <article class="job-card">
        <div>
          <h3>${escapeHtml(safeText(job.job_title))}</h3>

          <div class="job-company">
            ${escapeHtml(safeText(job.company))}
          </div>

          <div class="job-location">
            ⌖ ${escapeHtml(safeText(job.location))}
            <span style="padding:0 5px;color:#c5cad4">·</span>
            ${escapeHtml(safeText(job.experience, "Experience not listed"))}
          </div>

          <div class="job-description">
            ${escapeHtml(safeText(job.job_description)).slice(0, 460)}
          </div>

          ${skills ? `<div class="job-skills">${skills}</div>` : ""}

          <div class="job-footer">
            ${
              safeUrl
                ? `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer">View original vacancy ↗</a>`
                : ""
            }

            <span class="experience">
              ${escapeHtml(safeText(job.eligibility_reason, "India eligibility verified"))}
            </span>
          </div>
        </div>

        <span class="eligible-tag">✓ India eligible</span>
      </article>
    `;
  }).join("");

  if (!jobs.length && (latestResults.jobs || []).length) {
    $("jobs-list").innerHTML = `
      <div class="empty-state">
        <h3>No matching vacancies</h3>
        <p>Try another title, company, or skill.</p>
      </div>
    `;
  }
}


async function startScrape(event) {
  event.preventDefault();

  const button = $("start-button");
  const role = $("keywords").value.trim();

  if (!role) {
    showMessage(
      "Please enter a job role before starting discovery.",
      "error"
    );
    return;
  }

  button.disabled = true;

  $("start-button-text").textContent =
    "Discovery running...";

  setWorkflow(0);

  showMessage(
    `Searching Himalayas for ${role} vacancies. India eligibility will be checked before individual job pages are scraped.`,
    "info"
  );

  $("jobs-list").innerHTML = "";
  $("empty-state").style.display = "none";

  const body = {
    source_url: DEFAULT_SOURCE_URL,
    max_pages: Number($("max-pages").value),
    keywords: [role]
  };

  try {
    const response = await fetch(API.scrape, {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(body)
    });

    let data;

    try {
      data = await response.json();
    } catch {
      throw new Error(
        `Backend returned an invalid response. HTTP ${response.status}`
      );
    }

    if (!response.ok) {
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : JSON.stringify(data.detail || "The scraping request failed.")
      );
    }

    setWorkflow(4, true);

    renderJobs(data);

    showMessage(
      `Search completed for "${role}". ${data.total_jobs_discovered ?? 0} jobs discovered, ${data.total_job_pages_scraped ?? 0} detail pages scraped, and ${data.total_jobs_extracted ?? 0} vacancies extracted.`,
      "success"
    );

  } catch (error) {
    setWorkflow(-1);

    showMessage(
      error.message || "Unable to complete the discovery run.",
      "error"
    );

    $("empty-state").style.display = "block";

    $("empty-state").querySelector("h3").textContent =
      "Discovery could not be completed";

    $("empty-state").querySelector("p").textContent =
      "Check the error message and backend logs before trying again.";

  } finally {
    button.disabled = false;

    $("start-button-text").textContent =
      "Start discovery";

    checkHealth();
  }
}


async function loadSavedResults() {
  const button = $("load-results");

  button.disabled = true;
  button.textContent = "Loading...";

  try {
    const response = await fetch(API.results);
    const data = await response.json();

    if (!response.ok) {
      throw new Error(
        data.detail || "No saved results were found."
      );
    }

    renderJobs(data);

    showMessage(
      "Saved job results loaded successfully.",
      "success"
    );

  } catch (error) {
    showMessage(error.message, "error");

  } finally {
    button.disabled = false;
    button.textContent = "Load saved";
  }
}


function exportResults() {
  if (!latestResults) return;

  const blob = new Blob(
    [JSON.stringify(latestResults, null, 2)],
    { type: "application/json" }
  );

  const url = URL.createObjectURL(blob);

  const anchor = document.createElement("a");

  anchor.href = url;
  anchor.download = "job_vacancies.json";

  document.body.appendChild(anchor);

  anchor.click();
  anchor.remove();

  URL.revokeObjectURL(url);
}


// --------------------------------------------------
// EVENT LISTENERS
// --------------------------------------------------

$("scrape-form").addEventListener(
  "submit",
  startScrape
);

$("load-results").addEventListener(
  "click",
  loadSavedResults
);

$("export-results").addEventListener(
  "click",
  exportResults
);

$("filter-input").addEventListener(
  "input",
  renderFilteredJobs
);

$("refresh-health").addEventListener(
  "click",
  checkHealth
);


// --------------------------------------------------
// INITIALIZATION
// --------------------------------------------------

$("source-url").value = DEFAULT_SOURCE_URL;

setWorkflow(-1);

checkHealth();