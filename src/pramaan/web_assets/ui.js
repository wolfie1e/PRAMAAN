export function node(tag, css, children = []) {
  const element = document.createElement(tag);
  if (css) element.className = css;
  element.append(...(Array.isArray(children) ? children : [children]));
  return element;
}

export function button(text, action, css = "button") {
  const element = node("button", css, text);
  element.type = "button";
  element.addEventListener("click", action);
  return element;
}

export function link(text, href, css = "link-button") {
  const element = node("a", css, text);
  element.href = href;
  return element;
}

export function heading(title, help, actions = []) {
  return node("header", "page-head", [
    node("div", "", [node("h1", "", title), node("p", "", help)]),
    node("div", "actions", actions),
  ]);
}

export function panel(title, help, right = []) {
  const content = node("section", "panel");
  const lead = node("div", "", [node("h2", "", title)]);
  if (help) lead.append(node("p", "", help));
  const head = node("header", "panel-head", [lead, ...right]);
  content.append(head);
  return content;
}

export const states = {
  ALLOW: "Allow",
  FLAG_FOR_AUDIT: "Flag for audit",
  BLOCK: "Block",
  DEFER: "Defer",
  ESCALATE: "Escalate",
  PASS: "Passed",
  FAIL: "Failed",
  ACCEPT: "Accepted",
  REJECT: "Rejected",
  VIOLATED: "Violated",
  UNKNOWN: "Unknown",
  SATISFIED: "Satisfied",
  NO_DECISION: "No decision",
};

export function human(value) {
  if (!value) return "—";
  if (states[value]) return states[value];
  const words = String(value).toLowerCase().split("_");
  return words.map(word => ["ai", "asr", "rbi", "sms", "api", "hmac"].includes(word) ? word.toUpperCase() : word)
    .join(" ").replace(/^./, first => first.toUpperCase());
}

export function badge(value) {
  const element = node("span", "badge", human(value));
  const color = String(value ?? "").toLowerCase();
  if (/^[a-z_]+$/.test(color)) element.classList.add(color);
  return element;
}

export const count = value => typeof value === "number" ? new Intl.NumberFormat("en-US").format(value) : "—";
export const digits = value => typeof value === "number" ? new Intl.NumberFormat("en-US", {maximumFractionDigits: 2}).format(value) : "—";
export const millis = microseconds => typeof microseconds === "number" ? digits(microseconds / 1000) + " ms" : "—";

export function instant(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return String(value);
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata"
  }).format(date) + " IST";
}

export function table(headers, rows) {
  const top = node("tr");
  for (const label of headers) {
    const th = node("th", "", label);
    th.scope = "col";
    top.append(th);
  }
  const body = node("tbody");
  for (const cells of rows) {
    body.append(node("tr", "", cells.map(cell => node("td", "", cell))));
  }
  return node("div", "table-scroll", [
    node("table", "", [node("thead", "", top), body]),
  ]);
}

export function blank(message, action) {
  const empty = node("div", "empty", node("p", "", message));
  if (action) empty.append(action);
  return empty;
}

export function note(main, sub, css = "") {
  return node("div", css, [node("span", "", main), node("span", "field-note", sub)]);
}

export function factList(pairs) {
  return node("dl", "facts", pairs.flatMap(([term, detail]) => [
    node("dt", "", term),
    node("dd", "", detail === null || detail === undefined ? "—" : String(detail)),
  ]));
}

export function filterInput(label, placeholder) {
  const input = node("input");
  input.type = "search";
  input.placeholder = placeholder;
  return [node("label", "", [label, input]), input];
}

export function selectInput(label, choices) {
  const select = node("select");
  for (const [value, title] of choices) {
    const option = node("option", "", title);
    option.value = value;
    select.append(option);
  }
  return [node("label", "", [label, select]), select];
}

export function inspect(label, title, body) {
  const dialog = document.getElementById("inspector");
  document.getElementById("inspector-title").textContent = title;
  document.getElementById("inspector-label").textContent = label;
  document.getElementById("inspector-body").replaceChildren(body);
  if (!dialog.open) dialog.showModal();
}

export async function request(url, method = "GET") {
  const options = method === "POST" ? {method, headers: {"Content-Type": "application/json"}, body: "{}"} : {};
  const response = await fetch(url, options);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : "The server could not complete the request.");
  }
  return response.json();
}
