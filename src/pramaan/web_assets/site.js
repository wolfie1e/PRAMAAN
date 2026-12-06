import {overview} from "./overview.js";
import {evidence, scenarioResult, scenarios} from "./explore.js";
import {openDecision} from "./decision.js";
import {benchmarks, policies} from "./reference.js";
import {verification} from "./verification.js";
import {blank, button, heading, node, panel, request} from "./ui.js";

const page = document.getElementById("page");
const main = document.getElementById("main");
const notice = document.getElementById("notice");
const menu = document.getElementById("menu-toggle");
const dialog = document.getElementById("inspector");
const status = document.getElementById("service-status");
const routes = {
  overview: ["Overview", overview],
  evidence: ["Decision explorer", evidence],
  scenarios: ["Scenario runner", scenarios],
  verification: ["Verification", verification],
  policies: ["Policies", policies],
  benchmarks: ["Benchmarks", benchmarks],
};
const scenarioResults = new Map();
let data;
let auditing = false;
let watching = false;

function current() {
  const key = location.hash.slice(1).split("?")[0];
  return Object.hasOwn(routes, key) ? key : "overview";
}

function message(text, isError = false) {
  notice.hidden = !text;
  notice.textContent = text;
  notice.classList.toggle("bad", isError);
}

function render(focus = false) {
  const key = current();
  const [title, view] = routes[key];
  document.getElementById("crumb").textContent = title;
  document.title = title + " | PRAMAAN";
  for (const link of document.querySelectorAll("nav [data-route]")) {
    if (link.dataset.route === key) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (!data) return;
  page.replaceChildren(...view(data, {
    auditing,
    runAudit,
    runScenario,
    scenarioResults,
    openDecision: decision => openDecision(decision, data.invariants),
  }));
  if (focus) main.focus({preventScroll: true});
}

async function load() {
  page.replaceChildren(node("div", "page-loading", "Loading the assurance workspace…"));
  try {
    const [workspace, audit] = await Promise.all([request("/v1/workspace"), request("/v1/workspace/audit")]);
    data = workspace;
    auditing = audit.status === "running";
    status.textContent = "Simulator ready";
    status.parentElement.dataset.ready = "true";
    render();
    if (auditing) {
      message(audit.message);
      void watchAudit();
    }
  } catch (error) {
    status.textContent = "Unavailable";
    status.parentElement.dataset.ready = "false";
    const empty = panel("Could not load evidence", "");
    empty.append(blank(error.message, button("Retry", load)));
    page.replaceChildren(heading("Assurance workspace", "Connect to the local PRAMAAN simulator."), empty);
  }
}

async function runScenario(id) {
  message("Running " + id + "…");
  try {
    const result = await request("/v1/workspace/scenarios/" + encodeURIComponent(id) + "/run", "POST");
    scenarioResults.set(id, result);
    message(id + (result.passed ? " passed." : " recorded a failed check."), !result.passed);
    scenarioResult(result);
  } catch (error) {
    message(error.message, true);
    throw error;
  }
}

async function watchAudit() {
  if (watching) return;
  watching = true;
  try {
    for (;;) {
      await new Promise(resolve => setTimeout(resolve, 1800));
      const audit = await request("/v1/workspace/audit");
      if (audit.status === "running") continue;
      data = await request("/v1/workspace");
      message(audit.message, audit.status === "failed");
      break;
    }
  } catch (error) {
    message(error.message, true);
  } finally {
    auditing = false;
    watching = false;
    render();
  }
}

async function runAudit() {
  if (auditing) return;
  auditing = true;
  message("Starting the sample audit…");
  render();
  try {
    const audit = await request("/v1/workspace/audit", "POST");
    message(audit.message);
    await watchAudit();
  } catch (error) {
    auditing = false;
    message(error.message, true);
    render();
  }
}

function menuState(open) {
  document.body.classList.toggle("nav-open", open);
  menu.setAttribute("aria-expanded", String(open));
}

menu.addEventListener("click", () => menuState(!document.body.classList.contains("nav-open")));
document.querySelectorAll("nav a").forEach(link => link.addEventListener("click", () => menuState(false)));
document.getElementById("inspector-close").addEventListener("click", () => dialog.close());
dialog.addEventListener("click", event => {
  if (event.target === dialog) dialog.close();
});
window.addEventListener("hashchange", () => {
  if (location.hash === "#main") return;
  menuState(false);
  window.scrollTo(0, 0);
  render(true);
});
window.addEventListener("keydown", event => {
  if (event.key === "Escape" && !dialog.open) menuState(false);
});

void load();
