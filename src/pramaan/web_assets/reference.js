import {badge, blank, button, count, digits, factList, heading, human, inspect, millis, node, note, panel, selectInput, table} from "./ui.js";

function policyDetails(item) {
  const body = node("div", "", factList([
    ["Kind", human(item.kind)], ["Effective from", item.effective_from],
    ["Effective until (exclusive)", item.effective_until ?? "Open-ended"],
    ["Applies to", item.entity_types?.join(", ") || "Configured policy scope"],
    ["Source", item.source?.title],
    ["Classification", human(item.source?.classification)],
  ]));
  body.append(node("h3", "detail-subtitle", "Rules"));
  for (const rule of item.rules) {
    body.append(node("details", "obligation", [
      node("summary", "", rule.invariant + " · " + human(rule.template)),
      node("div", "", [
        factList([
          ["Rule ID", rule.rule_id], ["Enforcement", human(rule.enforcement)],
          ["Severity", human(rule.severity)], ["Source paragraph", rule.source_paragraph],
        ]),
        node("pre", "", JSON.stringify(rule.params ?? {}, null, 2)),
      ]),
    ]));
  }
  inspect("Policy pack", item.pack_id + " · " + item.pack_version, body);
}

export function policies(data) {
  const list = panel("Versioned packs", "Effective dates use Asia/Kolkata. End dates are exclusive.");
  const choices = [["", "All pack types"], ...[...new Set(data.policies.map(item => item.kind))]
    .map(value => [value, human(value)])];
  const [label, filter] = selectInput("Pack type", choices);
  const content = node("div");
  list.append(node("div", "toolbar", label), content);
  function update() {
    const rows = data.policies.filter(item => !filter.value || filter.value === item.kind).map(item => [
      note(item.pack_id, "Version " + item.pack_version, "mono"),
      human(item.kind),
      item.effective_from,
      item.effective_until ?? "Open-ended",
      count(item.rules.length),
      button("Inspect", () => policyDetails(item), "link-button"),
    ]);
    content.replaceChildren(rows.length ? table(["Policy pack", "Type", "Effective from", "Effective until", "Rules", "Details"], rows) :
      blank("No matching policy packs."));
  }
  filter.addEventListener("change", update);
  update();
  const catalogue = panel("Invariant catalogue", count(Object.keys(data.invariants).length) + " safety controls.");
  catalogue.append(table(["Invariant", "Control"], Object.entries(data.invariants).map(([id, name]) => [
    node("span", "mono", id), name,
  ])));
  return [
    heading("Policies", "Inspect the active and historical rule packs used by PRAMAAN."),
    node("div", "section-stack", [list, catalogue]),
  ];
}

function benchmarkDetail(run, setup) {
  const body = node("div", "", [
    factList([
      ["Scope", setup.scope], ["Exclusions", setup.exclusions?.join(", ")], ["Seed", run.seed],
      ["Events", count(run.events)], ["Wall time", digits(run.seconds) + " s"], ["CPU time", digits(run.worker_cpu_seconds) + " s"],
      ["CPU cores equivalent", digits(run.cpu_cores_equivalent)],
      ["Peak RSS per worker", digits(run.max_worker_peak_rss_mib) + " MiB"],
      ["Sampled certificates", count(run.certificate_samples)], ["Errors", count(run.errors)],
    ]),
    node("h3", "detail-subtitle", "Latency distribution"),
    table(["Measurement", "P50", "P95", "P99"], [
      ["Kernel decision", run.event_kernel_us], ["Call audit", run.call_audit_us],
    ].map(([label, latency]) => [label, millis(latency?.p50), millis(latency?.p95), millis(latency?.p99)])),
  ]);
  inspect("Measured benchmark run", count(run.daily_calls) + " calls/day model · repeat " + count(run.repeat), body);
}

function benchmarkRows(runs, setup) {
  return table(["Calls/day model", "Calls processed", "Events/sec", "Kernel p99", "Peak worker RSS", "Evidence"], runs.map(run => [
    note(count(run.daily_calls), run.repeat ? "Repeat " + run.repeat : ""),
    count(run.calls_processed),
    digits(run.events_per_second),
    millis(run.event_kernel_us?.p99),
    digits(run.max_worker_peak_rss_mib) + " MiB",
    button("View metrics", () => benchmarkDetail(run, setup), "link-button"),
  ]));
}

export function benchmarks(data) {
  const section = node("div", "section-stack");
  const fullReport = data.benchmarks.full;
  const full = fullReport?.runs ?? [];
  const sampled = data.benchmarks.sampled?.runs ?? [];
  const fullPanel = panel("Full-volume audit", "Synthetic Mode A run with actual processed call counts.");
  if (full.length) {
    const run = full[0];
    const features = [
      [count(run.calls_processed), "Calls processed"],
      [count(run.events), "Events processed"],
      [digits(run.events_per_second), "Events/sec"],
      [millis(run.event_kernel_us?.p99), "Kernel p99"],
    ];
    const overview = node("div", "benchmark-overview");
    for (const [value, label] of features) overview.append(node("div", "", [
      node("strong", "number", value), node("p", "muted", label),
    ]));
    fullPanel.append(node("div", "panel-body", [overview, node("p", "muted",
      [fullReport.platform, "Python " + fullReport.python, count(run.workers) + " worker processes"].join(" · "))]));
    fullPanel.append(benchmarkRows(full, fullReport));
  } else {
    fullPanel.append(blank("No full-volume benchmark artifact is available."));
  }
  section.append(fullPanel);
  const sampledPanel = panel("Sampled workloads", "Windows sampled at each target volume. Calls processed shows the actual sample size.");
  sampledPanel.append(sampled.length ? benchmarkRows(sampled, data.benchmarks.sampled) : blank("No sampled benchmark artifact is available."));
  section.append(sampledPanel);

  const gate = data.report?.scenarios?.find(item => item.release_gate)?.release_gate;
  if (gate) {
    const release = panel("Model release gate", "Candidate and baseline evaluated on the same synthetic workload.");
    release.append(node("div", "panel-body", [
      node("div", "actions", ["Candidate", badge(gate.candidate.decision), "Baseline", badge(gate.control.decision)]),
      node("ul", "", gate.candidate.reasons.map(reason => node("li", "", reason))),
    ]));
    section.append(release);
  }
  return [heading("Benchmarks", "Inspect measured audit throughput and compare workload sizes."), section];
}
