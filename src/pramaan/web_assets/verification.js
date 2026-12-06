import {badge, blank, button, count, digits, factList, heading, human, inspect, instant, link, node, panel, request, table} from "./ui.js";

const exportFile = (title, name) => link(title, "/v1/workspace/artifacts/" + name, "button small");
const measuredRate = value => typeof value === "number" ? digits(value * 100) + "%" : "—";

function lineage(report) {
  const wrap = panel("Audit lineage", "The input fingerprint, deterministic replay digest, and saved chain anchor.");
  if (!report) {
    wrap.append(blank("Run the sample audit to create a verification record."));
    return wrap;
  }
  const audit = report.audit ?? {};
  const anchor = audit.anchor ?? {};
  const result = node("div", "verification-result");
  result.setAttribute("aria-live", "polite");
  const recheck = button("Verify current audit", async () => {
    recheck.disabled = true;
    result.replaceChildren(node("p", "muted", "Checking the recorded chain and decision certificates…"));
    try {
      const data = await request("/v1/workspace/verify", "POST");
      const ok = data.chain.ok && data.certificates?.failed === 0;
      result.replaceChildren(node("div", "actions", [
        badge(ok ? "PASS" : "FAIL"),
        node("span", "", count(data.chain.records) + " records inspected"),
      ]));
      if (data.certificates) {
        result.append(node("p", "muted", count(data.certificates.checked) + " certificates checked · "
          + count(data.certificates.failed) + " failures"));
      }
      if (data.chain.error) result.append(node("p", "muted", data.chain.error));
    } catch (error) {
      result.replaceChildren(node("p", "muted", error.message));
    } finally {
      recheck.disabled = false;
    }
  }, "button primary");
  const files = node("div", "actions", [recheck, exportFile("Audit log", "log"), exportFile("Anchor file", "anchor")]);
  const facts = factList([
    ["Generated", instant(report.generated_at)],
    ["Synthetic calls", report.sample?.calls ? count(report.sample.calls) : count(audit.sessions)],
    ["Seed", report.sample?.seed],
    ["Ledger records", count(anchor.count)],
    ["Hashing mode", anchor.mode],
    ["Input SHA-256", report.source_events?.sha256 ?? "Unavailable for this run"],
    ["Decision-set digest", audit.decision_set_digest],
    ["Audit chain head", anchor.head],
  ]);
  wrap.append(node("div", "panel-body", [facts, files, result]));
  return wrap;
}

function witness(name, mutant) {
  const solution = mutant.trace ?? [];
  const steps = mutant.gateway_replay?.trace ?? [];
  const body = node("div", "", [
    factList([["Solver result", (mutant.status ?? "").toUpperCase()],
      ["Gateway replay", mutant.gateway_replay?.blocked ? "Counterexample blocked" : "Review outcome"]]),
    node("h3", "detail-subtitle", "SMT witness"),
    table(["Step", "Action", "Relative time"], solution.map((step, index) => [
      String(index + 1), human(step.action), count(step.at_seconds) + " s",
    ])),
    node("h3", "detail-subtitle", "Gateway replay"),
    table(["Event", "Action", "Outcome", "Reasons"], steps.map(step => [
      node("span", "mono", step.event_id), human(step.action),
      badge(step.allowed ? "ALLOW" : "BLOCK"), step.reasons?.map(human).join(", ") || "—",
    ])),
  ]);
  inspect("Formal witness", human(name), body);
}

function formalRecord(formal) {
  const wrap = panel("Formal verification", "Inspect solver witnesses and their replay against the running gateway.",
    formal ? [exportFile("Formal report", "formal")] : []);
  if (!formal) {
    wrap.append(blank("No formal verification artifact is available."));
    return wrap;
  }
  const mutants = Object.entries(formal.mutants ?? {});
  wrap.append(node("div", "panel-body", factList([
    ["Bound", formal.bound + " steps"],
    ["Scope", formal.model_scope],
    ["Reference safety query", (formal.authorization_reference ?? "").toUpperCase()],
    ["Counterexamples blocked", count(mutants.filter(([, item]) => item.gateway_replay?.blocked).length) + " / " + count(mutants.length)],
  ])));
  wrap.append(table(["Weakened guard", "Solver result", "Gateway replay", "Trace"], mutants.map(([name, item]) => [
    human(name), String(item.status).toUpperCase(),
    badge(item.gateway_replay?.blocked ? "BLOCK" : "UNKNOWN"),
    button("Inspect trace", () => witness(name, item), "link-button"),
  ])));
  return wrap;
}

function robustnessRecord(robust) {
  const wrap = panel("Robustness suite", robust ? count(robust.passed) + " of " + count(robust.total) + " cases passed." : "",
    robust ? [exportFile("Robustness report", "robustness")] : []);
  if (!robust) {
    wrap.append(blank("No robustness artifact is available."));
    return wrap;
  }
  wrap.append(table(["Case", "Result", "Evidence"], robust.results.map(item => [
    item.title ?? human(item.id), badge(item.passed ? "PASS" : "FAIL"),
    button("Inspect result", () => inspect(item.id, item.title ?? human(item.id),
      node("pre", "", JSON.stringify(item, null, 2))), "link-button"),
  ])));
  return wrap;
}

function semanticRecord(evaluation) {
  const holdout = evaluation?.semantic?.hybrid?.heldout;
  const perturbations = evaluation?.asr ?? [];
  const wrap = panel("Language and transcript robustness", "Held-out text performance and controlled transcript perturbations.");
  if (!holdout) {
    wrap.append(blank("No semantic evaluation artifact is available."));
    return wrap;
  }
  wrap.append(node("div", "panel-body", factList([
    ["Held-out examples", count(holdout.examples)], ["Hybrid micro F1", measuredRate(holdout.micro.f1)],
    ["ASR verdicts matched", count(perturbations.filter(item => item.passed).length) + " / " + count(perturbations.length)],
  ])));
  wrap.append(table(["Perturbation", "Original", "Perturbed", "Expected", "Details"], perturbations.map(item => [
    human(item.case), badge(item.observed.clean.decision), badge(item.observed.perturbed.decision),
    badge(item.expected_perturbed),
    button("Inspect transcript", () => inspect("ASR evaluation", human(item.case), node("div", "", [
      node("h3", "detail-subtitle", "Original transcript"), node("blockquote", "", item.original_text),
      node("h3", "detail-subtitle", "Perturbed transcript"), node("blockquote", "", item.perturbed_text),
      factList([["Observed", human(item.observed.perturbed.decision)],
        ["Reasons", item.observed.perturbed.reasons.map(human).join(", ") || "—"]]),
    ])), "link-button"),
  ])));
  return wrap;
}

export function verification(data) {
  return [
    heading("Verification", "Recheck an audit and inspect how PRAMAAN validates its safety controls."),
    node("div", "section-stack", [
      lineage(data.report),
      formalRecord(data.checks?.formal),
      robustnessRecord(data.checks?.robustness),
      semanticRecord(data.checks?.semantic),
    ]),
  ];
}
