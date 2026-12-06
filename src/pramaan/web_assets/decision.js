import {badge, blank, button, count, factList, human, inspect, instant, node, request} from "./ui.js";

const currency = new Intl.NumberFormat("en-IN", {style: "currency", currency: "INR"});
let opened = 0;

function fields(values) {
  return Object.entries(values ?? {}).filter(([, value]) => value !== null && value !== undefined)
    .map(([key, value]) => [
      human(key.replace(/_paise$/, "")),
      key.endsWith("_paise") && typeof value === "number" ? currency.format(value / 100)
        : typeof value === "boolean" ? (value ? "Yes" : "No")
        : typeof value === "object" ? JSON.stringify(value)
        : String(value),
    ]);
}

function summary(decision) {
  return node("div", "decision-summary", [
    node("div", "actions", [badge(decision.severity), badge(decision.decision_type),
      badge(decision.counterfactual ?? decision.decision_type)]),
    factList([
      ["Event ID", decision.event_id],
      ["Timestamp", instant(decision.event_ts)],
      ["Tenant and lender", [decision.tenant_id, decision.lender_id].filter(Boolean).join(" · ")],
      ["Borrower and session", [decision.borrower_id, decision.session_id].filter(Boolean).join(" · ")],
      ["Policy version", decision.policy_version],
      ["Ledger version", decision.financial_snapshot_version],
    ]),
  ]);
}

function rules(decision, names) {
  const obligations = [...(decision.obligations ?? [])];
  const order = {VIOLATED: 0, UNKNOWN: 1, SATISFIED: 2};
  obligations.sort((a, b) => (order[a.status] ?? 3) - (order[b.status] ?? 3));
  const body = node("div", "decision-section", [
    node("h3", "detail-subtitle", count(obligations.length) + " policy obligations"),
  ]);
  for (const check of obligations) {
    const facts = fields(check.facts);
    const detail = node("details", "obligation", [
      node("summary", "", [
        badge(check.status), " " + check.invariant + " · " + human(check.reason_code),
      ]),
      node("div", "", [
        node("p", "muted", names[check.invariant] ?? check.invariant),
        factList([
          ["Rule", check.rule_id],
          ["Enforcement", human(check.enforcement)],
          ["Evidence IDs", check.evidence?.join(", ") || "—"],
          ...facts,
        ]),
      ]),
    ]);
    if (check.status === "VIOLATED" && body.children.length === 1) detail.open = true;
    body.append(detail);
  }
  if (decision.semantic_findings?.length) {
    const observations = node("details", "obligation", [
      node("summary", "", count(decision.semantic_findings.length) + " semantic findings"),
      node("pre", "", JSON.stringify(decision.semantic_findings, null, 2)),
    ]);
    body.append(observations);
  }
  if (decision.recommended_remediation?.length) {
    body.append(node("h3", "detail-subtitle", "Recommended action"),
      node("ul", "", decision.recommended_remediation.map(item => node("li", "", item))));
  }
  return body;
}

function sourceEvent(event, decision, names) {
  const {text, ...payload} = event.payload ?? {};
  const metadata = [event.event_id, event.source, instant(event.at)].filter(Boolean).join(" · ");
  const title = node("div", "timeline-title", [
    node("strong", "", human(event.event_type)),
    ...(event.cited ? [node("span", "badge cited", "Cited evidence")] : []),
  ]);
  const detail = node("details", "timeline-event" + (event.cited ? " is-cited" : ""), [
    node("summary", "", [title, node("small", "muted", metadata)]),
    node("div", "timeline-detail", [
      factList([["Speaker or actor", human(event.actor)], ["Event sequence", event.sequence], ...fields(payload)]),
    ]),
  ]);
  if (typeof text === "string" && text) detail.querySelector(".timeline-detail").prepend(node("blockquote", "", text));
  if (event.decision_id && event.decision_id !== decision.decision_id) {
    detail.querySelector(".timeline-detail").append(button("Inspect linked decision",
      () => openDecision({decision_id: event.decision_id, event_type: event.event_type}, names), "link-button"));
  }
  if (event.event_id === decision.event_id) detail.open = true;
  return detail;
}

function timeline(detail, names) {
  const {decision, source} = detail;
  const log = node("div", "decision-section");
  if (source.status === "matched") {
    log.append(node("h3", "detail-subtitle", "Source events"),
      node("p", "muted", count(source.items.length) + " shown · input SHA-256 matches the audit."));
    const entries = node("div", "timeline-list");
    source.items.forEach(item => entries.append(sourceEvent(item, decision, names)));
    log.append(entries);
    if (source.unresolved?.length) {
      log.append(node("p", "muted", "Unresolved references: " + source.unresolved.join(", ")));
    }
  } else {
    const explanations = {
      unrecorded: "A fresh sample audit records the input fingerprint for source-event review.",
      missing: "The saved source file is unavailable for this audit.",
      mismatch: "The current source file differs from the input recorded for this audit.",
    };
    log.append(blank(explanations[source.status] ?? "Source events are unavailable."));
  }
  if (detail.related.length) {
    log.append(node("h3", "detail-subtitle", "Decisions in this session"));
    for (const row of detail.related) {
      log.append(node("div", "related-row", [
        node("span", "", [human(row.event_type), node("small", "field-note", row.event_id)]),
        badge(row.counterfactual ?? row.decision_type),
        ...(row.decision_id !== decision.decision_id
          ? [button("Inspect", () => openDecision(row, names), "link-button")] : []),
      ]));
    }
  }
  return log;
}

function digestValue(title, hex) {
  const copy = button("Copy", async () => {
    try {
      await navigator.clipboard.writeText(hex);
      copy.textContent = "Copied";
    } catch {
      copy.textContent = "Select the hash";
    }
  }, "button small");
  copy.setAttribute("aria-label", "Copy " + title.toLowerCase());
  return node("div", "digest", [node("div", "digest-head", [node("strong", "", title), copy]), node("pre", "mono", hex)]);
}

function certificate(detail) {
  const {record, decision, certificate: integrity} = detail;
  return node("div", "decision-section", [
    node("h3", "detail-subtitle", "Independent certificate check"),
    badge(integrity.failed === 0 ? "PASS" : "FAIL"),
    ...(integrity.examples ?? []).flatMap(item => item.errors.map(error => node("p", "", human(error)))),
    factList([
      ["Audit record index", record.i],
      ["Kernel version", decision.kernel_version],
      ["Decision latency", decision.evaluation_latency_us ? count(decision.evaluation_latency_us) + " µs" : "—"],
      ["Complete context", decision.context_complete ? "Yes" : "No"],
    ]),
    digestValue("Decision digest", decision.digest),
    digestValue("Record hash", record.hash),
    digestValue("Previous record hash", record.prev),
  ]);
}

export async function openDecision(entry, invariantNames) {
  const id = ++opened;
  inspect("Decision evidence", human(entry.event_type), node("p", "muted", "Loading audited evidence…"));
  try {
    const detail = await request("/v1/workspace/decisions/" + encodeURIComponent(entry.decision_id));
    if (id !== opened || !document.getElementById("inspector").open) return;
    const body = node("div", "", summary(detail.decision));
    const tabs = node("div", "segments inspector-tabs");
    const contents = node("div");
    const components = [
      ["Policy obligations", () => rules(detail.decision, invariantNames)],
      ["Event timeline", () => timeline(detail, invariantNames)],
      ["Certificate", () => certificate(detail)],
    ];
    function choose(index) {
      controls.forEach((control, position) => control.setAttribute("aria-pressed", String(index === position)));
      contents.replaceChildren(components[index][1]());
    }
    const controls = components.map(([title], index) => button(title, () => choose(index), ""));
    tabs.append(...controls);
    body.append(tabs, contents);
    choose(0);
    inspect("Decision evidence", human(detail.decision.event_type), body);
  } catch (error) {
    if (id === opened && document.getElementById("inspector").open) {
      inspect("Decision evidence", human(entry.event_type), blank(error.message || "Could not load the decision."));
    }
  }
}
