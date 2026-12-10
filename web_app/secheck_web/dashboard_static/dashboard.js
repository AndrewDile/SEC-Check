/* The latency dashboard: reads /dashboard/summary (see secheck_web/timing.py) and draws it. */
"use strict";

const PARTS = [
  ["Browser", "Browser_ms", "part-browser"],
  ["Network", "Network_ms", "part-network"],
  ["Web app", "WebApp_ms", "part-webapp"],
  ["Core API", "Core_ms", "part-core"],
];
const PART_NAME = { Browser: "Browser", Network: "Network", WebApp: "Web app", Core: "Core API" };

const $ = sel => document.querySelector(sel);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ms = v => (v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`);
const when = iso => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });

/** A stacked bar of the average parts, with the same numbers written out beneath it. */
function breakdown(avg) {
  const total = PARTS.reduce((sum, [, key]) => sum + avg[key], 0) || 1;
  const bar = PARTS.map(([name, key, cls]) =>
    `<span class="${cls}" style="width:${(100 * avg[key] / total).toFixed(2)}%"></span>`).join("");
  const list = PARTS.map(([name, key]) => `<li>${esc(name)} ${ms(avg[key])}</li>`).join("");
  return `<div class="parts" aria-hidden="true">${bar}</div><ul class="part-list">${list}</ul>`;
}

function render(s) {
  const covered = s.Records === 1 ? "1 action" : `${s.Records} actions`;
  // The time changes on every refresh, so screen readers always hear that it happened
  const updated = new Date().toLocaleTimeString(undefined, { timeStyle: "medium" });
  $("#coverage").textContent = `${covered} since ${when(s.Since)} (keeps the last ${s.Max_Records}). Updated ${updated}.`;
  $("#empty").hidden = s.Records > 0;
  $("#actions").hidden = s.Records === 0;
  $("#overall").hidden = !s.Overall;
  if (s.Overall) {
    const o = s.Overall;
    $("#overall-body").innerHTML = `
      <dl class="stats">
        <div><dt>Median wait</dt><dd data-testid="dash-median">${ms(o.Median_ms)}</dd></div>
        <div><dt>95th percentile</dt><dd>${ms(o.P95_ms)}</dd></div>
        <div><dt>Slowest</dt><dd>${ms(o.Max_ms)}</dd></div>
        <div><dt>Largest part on average</dt><dd>${esc(PART_NAME[o.Slowest_Component])}</dd></div>
      </dl>
      ${breakdown(o.Average)}`;
  }
  $("#actions tbody").innerHTML = s.Actions.map(a => `
    <tr data-testid="dash-action" data-action="${esc(a.Action)}">
      <th scope="row">${esc(a.Action)}</th>
      <td class="num">${a.Count}</td>
      <td class="num">${ms(a.Median_ms)}</td>
      <td class="num">${ms(a.P95_ms)}</td>
      <td class="num">${ms(a.Max_ms)}</td>
      <td>${breakdown(a.Average)}</td>
      <td>${esc(PART_NAME[a.Slowest_Component])}</td>
    </tr>`).join("");
}

let loading = false;

/** Not `disabled` while loading: a disabled button loses keyboard focus to the top of the page. */
async function load() {
  if (loading) return;
  loading = true;
  const button = $("#refresh");
  button.setAttribute("aria-disabled", "true");
  try {
    const res = await fetch("summary", { headers: { Accept: "application/json" }, cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    render(await res.json());
  } catch (e) {
    $("#coverage").textContent = `Couldn't load the timings (${e.message}).`;
  } finally {
    loading = false;
    button.removeAttribute("aria-disabled");
  }
}

// ------------------------------------------------------------------ test mode (secheck_web/test_mode.py)
function showTestMode(t) {
  const by = t.Changed_By ? `Turned ${t.Test_Mode ? "on" : "off"} by ${t.Changed_By}, ${when(t.Changed_At)}.`
                          : `On since the web app started, ${when(t.Changed_At)}.`;
  $("#test-mode-status").textContent = t.Test_Mode
    ? `Test mode is on: /system is open and dev mode is offered. ${by}`
    : `Test mode is off: /system is closed and only password login works. ${by}`;
  const button = $("#test-mode-toggle");
  button.textContent = t.Test_Mode ? "Turn test mode off" : "Turn test mode on";
  button.dataset.next = String(!t.Test_Mode);
  button.hidden = false;
}

let switching = false;

async function testMode(method, body) {
  const res = await fetch("test-mode", {
    method, cache: "no-store",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  showTestMode(await res.json());
}

/** Not `disabled` while switching, so keyboard focus stays on the button. */
async function toggleTestMode() {
  if (switching) return;
  switching = true;
  const button = $("#test-mode-toggle");
  button.setAttribute("aria-disabled", "true");
  try {
    await testMode("PUT", { Test_Mode: button.dataset.next === "true" });
  } catch (e) {
    $("#test-mode-status").textContent = `Couldn't change test mode (${e.message}).`;
  } finally {
    switching = false;
    button.removeAttribute("aria-disabled");
  }
}

$("#test-mode-toggle").addEventListener("click", toggleTestMode);

// ------------------------------------------------------------------ reset database (dashboard.py)
const resetButton = $("#reset-db");
const confirmBox = $("#reset-confirm");
let resetting = false;

/** Show or hide the confirmation. Focus goes to its heading, so screen readers read the warning,
 *  and back to the top-bar button when it closes. */
function showResetConfirm(open) {
  confirmBox.hidden = !open;
  resetButton.setAttribute("aria-expanded", String(open));
  if (open) {
    $("#reset-status").textContent = "";
    $("#reset-heading").focus();
  } else {
    resetButton.focus();
  }
}

async function resetDatabase() {
  if (resetting) return;
  resetting = true;
  const yes = $('[data-testid="reset-confirm-yes"]');
  yes.setAttribute("aria-disabled", "true");
  let message;
  try {
    const res = await fetch("reset", {
      method: "POST", cache: "no-store",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ Confirm: "RESET", Sample_Teams: $("#reset-teams").checked }),
    });
    const out = await res.json().catch(() => ({}));
    const teams = out.Sample_Teams && out.Sample_Teams.length ? ` Sample teams recreated: ${out.Sample_Teams.join(", ")}.` : "";
    message = res.ok ? `Database reset by ${out.Reset_By}, ${when(out.Reset_At)}.${teams}`
                     : `${out.Completed_Steps ? "" : "The database wasn't reset: "}${out.Message || `HTTP ${res.status}`}`;
  } catch (e) {
    message = `The database wasn't reset (${e.message}).`;
  } finally {
    resetting = false;
    yes.removeAttribute("aria-disabled");
  }
  showResetConfirm(false);
  $("#reset-status").textContent = message;
}

resetButton.addEventListener("click", () => showResetConfirm(confirmBox.hidden));
$('[data-testid="reset-confirm-cancel"]').addEventListener("click", () => showResetConfirm(false));
$('[data-testid="reset-confirm-yes"]').addEventListener("click", resetDatabase);
confirmBox.addEventListener("keydown", e => { if (e.key === "Escape") showResetConfirm(false); });
testMode("GET").catch(e => { $("#test-mode-status").textContent = `Couldn't read test mode (${e.message}).`; });

$("#refresh").addEventListener("click", load);
load();
