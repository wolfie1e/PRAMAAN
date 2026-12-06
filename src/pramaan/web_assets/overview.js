import {badge, blank, button, count, digits, heading, human, instant, link, node, note, panel, table} from "./ui.js";

const tones = {ALLOW: "allow", FLAG_FOR_AUDIT: "flag", BLOCK: "block", DEFER: "defer", ESCALATE: "escalate"};

function auditSummary(report) {
  const audit = report.audit;
  const verified = audit.chain_verified && report.certificates.failed === 0;
  const state = node("p", "label", [node("i"), "Latest sample audit"]);
  const summary = node("div", "", [
    state,
    node("h2", "", verified ? "Audit verified" : "Audit needs review"),
    node("p", "", verified
      ? "The audit chain and every decision certificate passed verification."
      : "Review the audit chain or decision certificate failures."),
    node("p", "hero-date", "Completed " + instant(report.generated_at)),
  ]);
  const metrics = node("div", "hero-metrics", [
    node("div", "hero-metric", [node("strong", "", count(audit.events)), node("span", "", "Events processed")]),
    node("div", "hero-metric", [
      node("strong", "", count(report.certificates.checked)),
      node("span", "", "Certificates checked"),
    ]),
  ]);
  return node("section", "hero", [summary, metrics]);
}

function chart(report) {
  const wrap = panel("Decision outcomes", "Compare historical findings with policy outcomes.");
  const caption = node("div", "panel-body");
  const tabs = node("div", "segments");
  const choices = [["by_type", "Mode A"], ["counterfactual", "Mode B projection"]];
  const controls = choices.map(([key, name]) => [key, button(name, () => update(key), "")]);
  for (const [, control] of controls) tabs.append(control);
  wrap.querySelector(".panel-head").append(tabs);
  wrap.append(caption);

  function update(key) {
    for (const [value, control] of controls) control.setAttribute("aria-pressed", String(key === value));
    const outcomes = report.audit[key] ?? {};
    const entries = Object.entries(outcomes).sort((first, second) => second[1] - first[1]);
    const total = entries.reduce((sum, [, amount]) => sum + amount, 0);
    if (!total) {
      caption.replaceChildren(blank("No outcomes were recorded."));
      return;
    }
    const bar = node("div", "stack-bar");
    bar.setAttribute("aria-hidden", "true");
    const breakdown = [];
    for (const [state, amount] of entries) {
      const percent = amount / total * 100;
      const tone = "tone-" + (tones[state] ?? "flag");
      const block = node("span", tone);
      block.style.width = percent + "%";
      block.title = human(state) + " · " + count(amount);
      bar.append(block);
      breakdown.push(node("div", "metric-row", [
        node("span", "", [node("i", "legend-key " + tone), human(state)]),
        node("span", "", [node("strong", "", count(amount)), node("small", "", digits(percent) + "%")]),
      ]));
    }
    caption.replaceChildren(bar, ...breakdown);
  }
  update("by_type");
  return wrap;
}

function checks(data, report) {
  const wrap = panel("Verification checks", "Results from the sample audit and verification suite.");
  const formal = data.checks?.formal;
  const robust = data.checks?.robustness;
  const checked = [
    ["Audit chain", report.audit.chain_verified, report.audit.chain_verified ? "Verified" : "Mismatch"],
    ["Deterministic replay", report.determinism.deterministic,
      count(report.determinism.shuffled_replays) + " shuffled replays"],
    ["Mandatory scenarios", report.scenarios_total ? report.scenarios_total === report.scenarios_passed : null,
      report.scenarios_total ? report.scenarios_passed + "/" + report.scenarios_total + " passed" : "No run"],
    ["Formal verification", formal?.passed, formal?.bound ? formal.bound + "-step model" : "No report"],
    ["Robustness suite", robust ? robust.passed === robust.total : null,
      robust ? robust.passed + "/" + robust.total + " passed" : "No report"],
  ];
  wrap.append(node("div", "panel-body", checked.map(([label, passed, info]) =>
    node("div", "check-row", [
      node("span", "check-icon " + (passed === true ? "" : passed === false ? "bad" : "unknown"),
        passed === true ? "✓" : passed === false ? "!" : "–"),
      node("strong", "", label),
      node("small", "", info),
    ]))));
  return wrap;
}

export function decisionTable(decisions, open, expanded = false) {
  const columns = ["Event", ...(expanded ? ["Tenant", "Audit verdict"] : []), "Severity", "Policy outcome", "Invariant", "Details"];
  return table(columns, decisions.map(item => [
    note(human(item.event_type), item.event_id),
    ...(expanded ? [item.tenant_id, badge(item.decision_type)] : []),
    badge(item.severity),
    badge(item.counterfactual ?? item.decision_type),
    node("span", "mono", item.violated_invariants?.join(", ") || "—"),
    button("Inspect", () => open(item), "link-button"),
  ]));
}

function highestViolations(report, invariantNames) {
  const entries = Object.entries(report.audit.violations_by_invariant ?? {}).sort(([, a], [, b]) => b - a).slice(0, 6);
  const wrap = panel("Most frequently violated controls", "Open a control to see the decisions that cited it.");
  if (!entries.length) {
    wrap.append(blank("No invariant violations were recorded."));
    return wrap;
  }
  const maximum = entries[0][1];
  const results = node("div", "panel-body ranked-list");
  for (const [id, amount] of entries) {
    const bar = node("div", "rank-track", node("i"));
    bar.firstElementChild.style.width = (100 * amount / maximum) + "%";
    bar.setAttribute("aria-hidden", "true");
    results.append(link("", "#evidence?invariant=" + encodeURIComponent(id), "rank-row"));
    results.lastElementChild.append(
      node("span", "", [node("small", "mono", id), node("strong", "", invariantNames[id] ?? id)]),
      bar, node("span", "rank-value", count(amount)),
    );
  }
  wrap.append(results);
  return wrap;
}

function auditRecord(report) {
  const audit = report.audit;
  const wrap = panel("Audit record", "How this run was processed.", [link("Open verification", "#verification")]);
  const entries = [
    ["Sessions", count(audit.sessions)],
    ["Kernel decision p95", digits((audit.latency_us?.p95 ?? 0) / 1000) + " ms"],
    ["Kernel decision p99", digits((audit.latency_us?.p99 ?? 0) / 1000) + " ms"],
    ["Audit throughput", count(Math.round(audit.events_per_second)) + " events/sec"],
    ["Full sample run", digits(report.seconds_total) + " s"],
    ["Recorded faults detected", count(report.detection?.detected) + " / " + count(report.detection?.labels)],
  ];
  wrap.append(node("div", "panel-body", entries.map(([label, value]) =>
    node("div", "metric-row", [node("span", "", label), node("strong", "", value)]))));
  return wrap;
}

export function overview(data, hooks) {
  const report = data.report;
  const actions = [link("Run a scenario", "#scenarios", "button primary")];
  if (report) actions.unshift(link("Download report", "/v1/workspace/report", "button"));
  const auditButton = button(hooks.auditing ? "Audit in progress…" : "Run sample audit", hooks.runAudit);
  auditButton.disabled = hooks.auditing;
  actions.unshift(auditButton);
  const header = heading("Assurance overview", "Audit financial voice-agent decisions and replay safety scenarios.", actions);
  if (!report) {
    const empty = panel("Sample audit", "");
    empty.append(blank("Run the sample audit to generate decision evidence and verification results."));
    return [header, empty];
  }

  const preview = panel("Flagged decisions", "Sampled from the latest audit.", [link("Open explorer", "#evidence")]);
  const decisions = report.sample_decisions ?? [];
  preview.append(decisions.length ? decisionTable(decisions.slice(0, 6), hooks.openDecision) :
    blank("The latest report contains no flagged decisions in its sample."));
  const group = node("div", "board", [chart(report), checks(data, report)]);
  const context = node("div", "board", [highestViolations(report, data.invariants), auditRecord(report)]);
  return [header, auditSummary(report), group, context, preview];
}
