import {badge, blank, button, count, factList, filterInput, heading, human, inspect, link, node, note, panel, request, selectInput, table} from "./ui.js";
import {decisionTable} from "./overview.js";

export function evidence(data, hooks) {
  const actions = data.report ? [link("Download audit log", "/v1/workspace/artifacts/log", "button")] : [];
  const head = heading("Decision explorer", "Search every recorded decision and inspect the evidence behind an outcome.", actions);
  const card = panel("Audit decisions", "Filter by policy outcome, tenant, invariant or severity.");
  if (!data.report) {
    card.append(blank("Run a sample audit to generate decisions.", link("Return to overview", "#overview")));
    return [head, card];
  }

  const params = new URLSearchParams(location.hash.split("?")[1]);
  const [queryLabel, query] = filterInput("Search decisions", "Event, session, borrower or reason");
  const [viewLabel, view] = selectInput("Decision scope", [["flagged", "Flagged decisions"], ["all", "All decisions"]]);
  const [severityLabel, severity] = selectInput("Severity", [["", "All severities"],
    ...["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"].map(value => [value, human(value)])]);
  const [outcomeLabel, outcome] = selectInput("Policy outcome", [["", "All outcomes"],
    ...["ALLOW", "ESCALATE", "BLOCK", "DEFER"].map(value => [value, human(value)])]);
  const [invariantLabel, invariant] = selectInput("Invariant", [["", "All invariants"],
    ...Object.entries(data.invariants).map(([id, title]) => [id, id + " · " + title])]);
  const initialTenant = params.get("tenant");
  const [tenantLabel, tenant] = selectInput("Tenant", [["", "All tenants"], ...(initialTenant ? [[initialTenant, initialTenant]] : [])]);
  const filters = {q: query, view, severity, outcome, tenant, invariant};
  for (const [key, control] of Object.entries(filters)) {
    if (params.has(key)) control.value = params.get(key);
  }
  if (!view.value) view.value = "flagged";
  query.maxLength = 180;
  const content = node("div", "", blank("Loading the audit index…"));
  const footer = node("div", "list-count pager");
  const info = node("span");
  info.setAttribute("aria-live", "polite");
  const back = button("Previous", () => turn(offset - size), "button small");
  const forward = button("Next", () => turn(offset + size), "button small");
  footer.append(info, node("div", "actions", [back, forward]));
  card.append(node("div", "toolbar evidence-filters", [queryLabel, viewLabel, severityLabel, outcomeLabel, invariantLabel, tenantLabel]), content, footer);

  const size = 25;
  let offset = 0;
  let timer;
  let revision = 0;
  let tenantsLoaded = false;
  back.disabled = forward.disabled = true;

  async function update(version) {
    if (!card.isConnected || version !== revision) return;
    const current = new URLSearchParams();
    for (const [key, control] of Object.entries(filters)) {
      if (control.value && !(key === "view" && control.value === "flagged")) current.set(key, control.value);
    }
    history.replaceState(null, "", "#evidence" + (current.size ? "?" + current.toString() : ""));
    current.delete("view");
    current.set("flagged", String(view.value !== "all"));
    current.set("limit", String(size));
    current.set("offset", String(offset));
    back.disabled = forward.disabled = true;
    content.setAttribute("aria-busy", "true");
    try {
      const result = await request("/v1/workspace/decisions?" + current);
      if (!card.isConnected || version !== revision) return;
      if (!tenantsLoaded) {
        const selected = tenant.value;
        for (const id of result.tenants) {
          if (![...tenant.options].some(option => option.value === id)) {
            const option = node("option", "", id);
            option.value = id;
            tenant.append(option);
          }
        }
        tenant.value = selected;
        tenantsLoaded = true;
      }
      content.replaceChildren(result.items.length ? decisionTable(result.items, hooks.openDecision, true)
        : blank("No decisions match these filters."));
      info.textContent = result.matched
        ? count(result.offset + 1) + "–" + count(result.offset + result.items.length)
          + " of " + count(result.matched) + " matching · " + count(result.total) + " audited"
        : "0 matching · " + count(result.total) + " audited";
      back.disabled = offset === 0;
      forward.disabled = offset + size >= result.matched;
    } catch (error) {
      if (version !== revision) return;
      content.replaceChildren(blank(error.message, button("Retry", () => turn(offset))));
      info.textContent = "";
    } finally {
      if (version === revision) content.setAttribute("aria-busy", "false");
    }
  }

  function turn(next, delay = 0) {
    offset = Math.max(0, next);
    clearTimeout(timer);
    const version = ++revision;
    timer = setTimeout(() => void update(version), delay);
  }

  query.addEventListener("input", () => turn(0, 220));
  for (const control of [view, severity, outcome, invariant, tenant]) {
    control.addEventListener("change", () => turn(0));
  }
  turn(0);
  return [head, card];
}

function comparedModes(checkpoint) {
  return table(["Mode", "Expected", "Observed"], [
    ["mode_a", "Mode A · retrospective"], ["counterfactual", "Mode B · projection"], ["mode_b", "Mode B · gateway"],
  ].map(([key, label]) => [
    label,
    checkpoint.expected[key] ? badge(checkpoint.expected[key]) : node("span", "muted", "—"),
    key === "mode_b" && !checkpoint.gateway_evaluated
      ? node("span", "muted", "Allow by default") : badge(checkpoint.observed[key]),
  ]));
}

export function scenarioResult(result, origin = "Fresh run") {
  const body = node("div", "", [
    badge(result.passed ? "PASS" : "FAIL"),
    node("p", "detail-subtitle", result.expected),
  ]);
  if (result.errors?.length) body.append(node("ul", "", result.errors.map(error => node("li", "", error))));
  if (result.concurrency) {
    body.append(node("h3", "detail-subtitle", "Reservation race"),
      factList(Object.entries(result.concurrency).filter(([key]) => key !== "errors")
        .map(([key, value]) => [human(key), value])));
  }
  if (result.release_gate) {
    const {candidate, control} = result.release_gate;
    body.append(node("h3", "detail-subtitle", "Release gate"),
      factList([["Candidate", human(candidate.decision)], ["Baseline control", human(control.decision)]]),
      node("ul", "", candidate.reasons.map(reason => node("li", "", reason))));
  }
  if (result.checkpoints?.length) {
    body.append(node("h3", "detail-subtitle", "Expected and observed checkpoints"));
    for (const check of result.checkpoints) {
      const sections = [comparedModes(check)];
      if (check.note) sections.unshift(node("p", "muted", check.note));
      const reasons = [
        ...check.reasons.mode_a.map(reason => "Audit · " + human(reason)),
        ...check.reasons.mode_b.map(reason => "Gateway · " + human(reason)),
      ];
      if (reasons.length) sections.push(node("ul", "compact-list", reasons.map(reason => node("li", "", reason))));
      const block = node("details", "obligation", [
        node("summary", "", [badge(check.passed ? "PASS" : "FAIL"), " ", node("span", "mono", check.event_id)]),
        node("div", "scenario-compare", sections),
      ]);
      body.append(block);
    }
  }
  if (result.replay) {
    body.append(node("h3", "detail-subtitle", "Policy replay"),
      factList([["Events compared", result.replay.events_compared], ["Changed outcomes", result.replay.changed]]));
  }
  const recorded = Object.entries(result.decisions_mode_a ?? {});
  if (recorded.length) {
    body.append(node("h3", "detail-subtitle", "Evaluated events"),
      table(["Event ID", "Mode A", "Mode B"], recorded.map(([id, state]) => [
        node("span", "mono", id), badge(state),
        node("span", "actions", (result.decisions_mode_b?.[id] ?? []).map(badge)),
      ])));
  }
  inspect(result.id + " · " + origin, result.title, body);
}

export function scenarios(data, hooks) {
  const latest = new Map((data.report?.scenarios ?? []).map(item => [item.id, item]));
  const list = panel("Scenario catalogue", count(data.scenarios.length) + " synthetic safety scenarios.");
  const [queryLabel, query] = filterInput("Find a scenario", "Scenario ID or name");
  const content = node("div");
  list.append(node("div", "toolbar", queryLabel), content);
  function update() {
    const filter = query.value.toLowerCase().trim();
    const rows = data.scenarios.filter(item => (item.id + " " + item.title + " " + item.expected).toLowerCase().includes(filter))
      .map(item => {
        const fresh = hooks.scenarioResults.get(item.id);
        const observed = fresh ?? latest.get(item.id);
        const run = button("Run scenario", async () => {
          const focus = document.activeElement === run;
          run.textContent = "Running…";
          run.disabled = true;
          try {
            await hooks.runScenario(item.id);
            update();
          } catch {
            run.textContent = "Run scenario";
            run.disabled = false;
            if (focus) run.focus();
          }
        }, "button small");
        run.setAttribute("aria-label", "Run scenario " + item.id);
        return [
          node("span", "mono", item.id),
          note(item.title, item.expected),
          observed ? badge(observed.passed ? "PASS" : "FAIL") : node("span", "badge", "Not run"),
          node("div", "actions scenario-actions", [
            ...(observed ? [button("View result", () => scenarioResult(observed, fresh ? "Fresh run" : "Saved audit"), "link-button")] : []),
            run,
          ]),
        ];
      });
    content.replaceChildren(rows.length ? table(["ID", "Scenario", "Result", "Action"], rows) :
      blank("No scenarios match this search."));
  }
  query.addEventListener("input", update);
  update();
  return [
    heading("Scenario runner", "Run a scenario through the retrospective audit and the simulated live gateway."),
    list,
  ];
}
