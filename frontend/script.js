const API = {
  health: "/api/health",
  scrape: "/api/scrape-jobs",
  results: "/api/results"
};

let latestResults = null;

const $ = (id) => document.getElementById(id);

function showMessage(message, type = "info") {
  const box = $("run-message");
  box.textContent = message;
  box.className = `run-message show ${type}`;
}

function setWorkflow(activeStep = 0, completed = false) {
  const ids = ["step-listing", "step-details", "step-eligibility", "step-ai"];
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
    if (!response.ok) throw new Error("Health endpoint unavailable");
    const data = await response.json();
    const ready = data.context_dev_configured && data.openrouter_configured;
    pill.classList.toggle("offline", !ready);
    pill.innerHTML = `<span class="status-dot"></span><span>${ready ? "Services configured" : "API keys missing"}</span>`;
    pill.title = `Context.dev: ${data.context_dev_configured ? "configured" : "missing"} | OpenRouter: ${data.openrouter_configured ? "configured" : "missing"} | Model: ${data.openrouter_model || "not reported"}`;
  } catch (error) {
    pill.classList.add("offline");
    pill.innerHTML = '<span class="status-dot"></span><span>Backend unavailable</span>';
    pill.title = error.message;
  }
}

function updateStats(data) {
  $("stat-discovered").textContent = data.total_jobs_discovered ?? "—";
  $("stat-scraped").textContent = data.total_job_pages_scraped ?? Math.max(0, (data.total_pages_scraped || 0) - 1);
  $("stat-eligible").textContent = data.total_india_eligible ?? "—";
  $("stat-extracted").textContent = data.total_jobs_extracted ?? (data.jobs || []).length;
}

function safeText(value, fallback = "Not specified") {
  if (value === null || value === undefined || String(value).trim() === "") return fallback;
  return String(value);
}

function renderJobs(data) {
  latestResults = data;
  const jobs = Array.isArray(data.jobs) ? data.jobs : [];
  $("result-count").textContent = jobs.length;
  $("export-results").disabled = false;
  updateStats(data);

  const date = data.generated_at ? new Date(data.generated_at).toLocaleString() : "Saved results";
  $("results-meta").innerHTML = `<span class="meta-dot"></span> ${jobs.length} India-eligible vacancy record(s) · Updated ${date}`;
  $("empty-state").style.display = jobs.length ? "none" : "block";
  if (!jobs.length) {
    $("empty-state").querySelector("h3").textContent = "No eligible vacancies found";
    $("empty-state").querySelector("p").textContent = "The run completed, but no scraped job detail page passed the India eligibility check.";
  }
  renderFilteredJobs();
}

function renderFilteredJobs() {
  if (!latestResults) return;
  const filter = $("filter-input").value.trim().toLowerCase();
  const jobs = (latestResults.jobs || []).filter(job => {
    const haystack = [
      job.job_title, job.company, job.location, job.experience,
      job.job_description, ...(job.skills || [])
    ].join(" ").toLowerCase();
    return haystack.includes(filter);
  });

  $("jobs-list").innerHTML = jobs.map(job => {
    const skills = (job.skills || []).map(skill => `<span class="skill-chip">${escapeHtml(skill)}</span>`).join("");
    const url = safeText(job.source_url, "");
    const safeUrl = /^https:\/\/himalayas\.app\//i.test(url) ? url : "";
    return `
      <article class="job-card">
        <div>
          <h3>${escapeHtml(safeText(job.job_title))}</h3>
          <div class="job-company">${escapeHtml(safeText(job.company))}</div>
          <div class="job-location">⌖ ${escapeHtml(safeText(job.location))} <span style="padding:0 5px;color:#c5cad4">·</span> ${escapeHtml(safeText(job.experience, "Experience not listed"))}</div>
          <div class="job-description">${escapeHtml(safeText(job.job_description)).slice(0, 460)}</div>
          ${skills ? `<div class="job-skills">${skills}</div>` : ""}
          <div class="job-footer">${safeUrl ? `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer">View original vacancy ↗</a>` : ""}
          <span class="experience">${escapeHtml(safeText(job.eligibility_reason, "India eligibility verified"))}</span></div>
        </div>
        <span class="eligible-tag">✓ India eligible</span>
      </article>`;
  }).join("");

  if (!jobs.length && (latestResults.jobs || []).length) {
    $("jobs-list").innerHTML = '<div class="empty-state"><h3>No matching vacancies</h3><p>Try another job title, company, or skill.</p></div>';
  }
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  })[char]);
}

async function startScrape(event) {
  event.preventDefault();
  const button = $("start-button");
  button.disabled = true;
  $("start-button-text").textContent = "Discovery running...";
  setWorkflow(0);
  showMessage("Starting the Context.dev listing crawl. The agent will then inspect individual job pages and verify India eligibility.", "info");
  $("jobs-list").innerHTML = "";
  $("empty-state").style.display = "none";

  const keywords = $("keywords").value.split(",").map(item => item.trim()).filter(Boolean);
  const body = {
    source_url: $("source-url").value.trim(),
    max_pages: Number($("max-pages").value),
    keywords
  };

  try {
    setWorkflow(0);
    const response = await fetch(API.scrape, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    setWorkflow(1);
    const data = await response.json();
    if (!response.ok) {
      const detail = typeof data.detail === "string" ? data.detail : "The scraping request failed.";
      throw new Error(detail);
    }
    setWorkflow(3, true);
    renderJobs(data);
    showMessage(`Discovery completed. ${data.total_jobs_discovered ?? 0} listing link(s) found, ${data.total_job_pages_scraped ?? 0} detail page(s) read, and ${data.total_india_eligible ?? 0} eligible vacancy record(s) extracted.`, "success");
  } catch (error) {
    setWorkflow(0);
    showMessage(error.message || "Unable to complete the discovery run.", "error");
    $("empty-state").style.display = "block";
    $("empty-state").querySelector("h3").textContent = "Discovery could not be completed";
    $("empty-state").querySelector("p").textContent = "Check the service status and backend logs, then try again.";
  } finally {
    button.disabled = false;
    $("start-button-text").textContent = "Start discovery";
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
    if (!response.ok) throw new Error(data.detail || "No saved results were found.");
    renderJobs(data);
    showMessage("Saved job results loaded successfully.", "success");
  } catch (error) {
    showMessage(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Load saved";
  }
}

function exportResults() {
  if (!latestResults) return;
  const blob = new Blob([JSON.stringify(latestResults, null, 2)], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "job_vacancies.json";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

$("scrape-form").addEventListener("submit", startScrape);
$("load-results").addEventListener("click", loadSavedResults);
$("export-results").addEventListener("click", exportResults);
$("filter-input").addEventListener("input", renderFilteredJobs);
$("refresh-health").addEventListener("click", checkHealth);

checkHealth();
