// Directory page. Every value from data.json goes into the page as text (textContent), never as HTML,
// and links are only kept when they point at github.com.
"use strict";

const RULES = {
  banned: { label: "No AI", cls: "banned" },
  disclose: { label: "Disclose AI help", cls: "disclose" },
  allowed: { label: "AI help welcome", cls: "allowed" },
  mixed: { label: "Mixed rules", cls: "mixed" },
  scoped: { label: "Rule for part of the project", cls: "mixed" },
  none: { label: "No written AI policy", cls: "none" },
};
const SAFE = {
  clear: ["Safe to open", "safe-clear"],
  caution: ["Read before opening", "safe-caution"],
  danger: ["Runs things on open", "safe-danger"],
};

const state = { rows: [], q: "", filters: new Set() };

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function gh(url) {
  return typeof url === "string" && url.startsWith("https://github.com/") ? url : null;
}

function link(url, text, cls) {
  const safe = gh(url);
  if (!safe) return el("span", cls, text);
  const a = el("a", cls, text);
  a.href = safe;
  a.rel = "noopener";
  return a;
}

function stars(n) {
  return n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1) + "k" : String(n);
}

function aiKey(row) {
  return row.ai.status === "unreviewed" ? "unreviewed" : row.ai.verdict;
}

function hasOutside(row) {
  return row.outside_prs && row.outside_prs.outside > 0;
}

function card(row) {
  const c = el("article", "card");
  const head = el("div", "head");
  head.append(link(row.url, row.name, "name"));
  head.append(el("span", "stars", "★ " + stars(row.stars)));
  c.append(head);
  if (row.alternative_to.length) c.append(el("p", "alt", "Alternative to " + row.alternative_to.join(", ")));
  if (row.description) c.append(el("p", "desc", row.description));

  const rule = el("div", "rule");
  if (row.ai.status === "unreviewed") {
    rule.classList.add("unreviewed");
    rule.append(el("strong", null, "AI rule not checked yet"));
    rule.append(el("span", "meta", "Read its contributing guide before you start."));
  } else {
    const r = RULES[row.ai.verdict] || RULES.none;
    rule.classList.add(r.cls);
    rule.append(el("strong", null, r.label));
    if (row.ai.quote) rule.append(el("q", "quote", row.ai.quote));
    const meta = el("span", "meta");
    if (row.ai.link) meta.append(link(row.ai.link, "source line"), " · ");
    meta.append("checked " + (row.ai.checked_on || ""));
    rule.append(meta);
    if (row.ai.note) rule.append(el("span", "note", row.ai.note));
    if (row.ai.status === "changed") {
      rule.append(el("span", "changed", "The policy file changed after this check. A new check is on the way."));
    }
  }
  c.append(rule);

  const facts = el("ul", "facts");
  const pr = row.outside_prs || {};
  facts.append(el("li", null, pr.merged
    ? `${pr.outside} of ${pr.merged} merged PRs from outside contributors`
    : "No merged PRs in the last 100 closed"));
  const g = row.good_first || {};
  if (g.label) {
    const li = el("li");
    li.append(link(`${row.url}/labels/${encodeURIComponent(g.label)}`,
      `${g.open}${g.capped ? "+" : ""} open good first issues`));
    facts.append(li);
  } else {
    facts.append(el("li", null, "No good first issue label"));
  }
  const s = SAFE[row.safe] || ["Not checked", "safe-caution"];
  facts.append(el("li", s[1], s[0]));
  if (row.inactive) facts.append(el("li", "inactive", "Inactive: archived or no push in 12 months"));
  c.append(facts);
  return c;
}

function matches(row) {
  if (row.inactive && !state.filters.has("inactive")) return false;
  const verdictFilters = ["allowed", "disclose", "banned", "mixed", "none", "unreviewed"].filter(f => state.filters.has(f));
  const key = aiKey(row) === "scoped" ? "mixed" : aiKey(row);  // one chip for mixed and part of the project rules
  if (verdictFilters.length && !verdictFilters.includes(key)) return false;
  if (state.filters.has("outside") && !hasOutside(row)) return false;
  if (state.filters.has("gfi") && !(row.good_first && row.good_first.open > 0)) return false;
  if (!state.q) return true;
  const hay = [row.name, row.repo, row.description, ...row.alternative_to, ...row.category].join(" ").toLowerCase();
  return state.q.split(/\s+/).every(w => hay.includes(w));
}

// Example searches are only offered when they find something in today's data.
function pruneExamples() {
  const saved = state.q;
  document.querySelectorAll(".ex").forEach(b => {
    state.q = b.textContent.toLowerCase();
    b.hidden = !state.rows.some(matches);
  });
  state.q = saved;
}

function render() {
  const list = document.getElementById("list");
  const shown = state.rows.filter(matches);
  list.replaceChildren(...shown.slice(0, 200).map(card));
  const checked = state.rows.filter(r => r.ai.status !== "unreviewed").length;
  document.getElementById("summary").textContent =
    `${shown.length} of ${state.rows.length} projects shown. ${checked} have an AI rule checked by a person.`;
}

function setQuery(q) {
  state.q = q.trim().toLowerCase();
  render();
}

document.getElementById("q").addEventListener("input", e => setQuery(e.target.value));
document.querySelectorAll(".ex").forEach(b => b.addEventListener("click", () => {
  document.getElementById("q").value = b.textContent;
  setQuery(b.textContent);
}));
document.querySelectorAll(".chip").forEach(b => b.addEventListener("click", () => {
  const f = b.dataset.f;
  if (state.filters.has(f)) state.filters.delete(f); else state.filters.add(f);
  b.setAttribute("aria-pressed", state.filters.has(f));
  render();
}));

fetch("data.json")
  .then(r => r.json())
  .then(data => {
    state.rows = data.rows.sort((a, b) => b.stars - a.stars);
    pruneExamples();
    render();
  })
  .catch(() => {
    document.getElementById("summary").textContent = "Could not load data.json. Opened as a file? Run python -m http.server in site/ and open http://localhost:8000.";
  });
