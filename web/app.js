/* CROW lab display: rotates security news briefs pulled from /api/news.
   All feed content is inserted as text (textContent), never as HTML. */
"use strict";

// Fallbacks for when the server can't be reached; normally config.json's "display" section wins.
const DEFAULTS = {
  title: "CROW",
  subtitle: "SECURITY OPERATIONS LAB",
  slide_seconds: 30,
  matrix_rain: true,
  timezone_label: "LOCAL",
};
const POLL_MS = 5 * 60 * 1000;           // check for fresh data
const RELOAD_AFTER_MS = 12 * 3600 * 1000; // full page reload, keeps a long-running kiosk tidy
const STALE_AFTER_MS = 3 * 3600 * 1000;
const PRIORITY_BARS = { GUARDED: 1, ELEVATED: 2, HIGH: 4, CRITICAL: 5 };
const HOT_TAGS = new Set(["ZERO-DAY", "EXPLOITED", "RANSOMWARE"]);
const WARM_TAGS = new Set(["BREACH", "RCE", "CRITICAL", "NATION-STATE", "SUPPLY-CHAIN"]);
const SCRAMBLE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#$%&@<>/\\|=+*";

// URL flags for previewing on a desktop: ?noboot skips the boot log, ?still disables text
// animations, ?slide=N starts on brief N, ?seconds=N overrides the slide duration.
// e.g. http://127.0.0.1:8080/?noboot&seconds=8
const FLAGS = new URLSearchParams(location.search);
if (FLAGS.has("still")) document.documentElement.classList.add("still");

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

const state = {
  data: null,
  cfg: { ...DEFAULTS },
  deck: [],
  index: -1,
  pending: null,
  slideTimer: null,
  anim: [],
  startedAt: Date.now(),
};

// ------------------------------------------------------------ data

async function loadNews() {
  const res = await fetch("/api/news", { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function applyData(data) {
  state.data = data;
  state.cfg = { ...DEFAULTS, ...(data.display || {}) };
  if (Number(FLAGS.get("seconds")) > 0) state.cfg.slide_seconds = Number(FLAGS.get("seconds"));
  const currentId = state.deck[state.index] && state.deck[state.index].id;
  state.deck = data.articles || [];
  // Carry on from where we were rather than jumping back to the first brief.
  const pos = state.deck.findIndex((a) => a.id === currentId);
  state.index = pos >= 0 ? pos : -1;
  document.documentElement.style.setProperty("--slide-ms", `${state.cfg.slide_seconds * 1000}ms`);
  renderBrand();
  renderStatus();
  renderKev();
  renderTicker();
}

async function poll() {
  try {
    const data = await loadNews();
    if (!state.data || data.generated !== state.data.generated) {
      // Swap in at the next slide boundary so a brief is never cut off mid-read.
      if (state.deck.length) state.pending = data;
      else { applyData(data); if (state.deck.length) nextSlide(); }
    }
    $("statFeed").textContent = "LIVE";
    $("statFeed").classList.remove("bad");
  } catch (err) {
    $("statFeed").textContent = "OFFLINE";
    $("statFeed").classList.add("bad");
  }
}

// ------------------------------------------------------------ header

function renderBrand() {
  const title = $("brandTitle");
  title.textContent = "";
  // First word in the logo's gold: "CROW TICKER" -> <gold>CROW</gold> TICKER
  const [first, ...rest] = state.cfg.title.split(" ");
  title.append(el("span", "accent", first));
  if (rest.length) title.append(" " + rest.join(" "));
  $("brandSub").textContent = state.cfg.subtitle;
  document.title = state.cfg.title;
}

function renderStatus() {
  const d = state.data;
  if (!d) return;
  const sources = d.sources || [];
  const ok = sources.filter((s) => s.ok).length;
  const srcEl = $("statSources");
  srcEl.textContent = `${ok}/${sources.length}`;
  srcEl.classList.toggle("warn", ok < sources.length);
  srcEl.classList.toggle("bad", sources.length > 0 && ok === 0);
  $("statArticles").textContent = String(state.deck.length).padStart(2, "0");
  updateSyncAge();
}

function updateSyncAge() {
  const d = state.data;
  const syncEl = $("statSync");
  if (!d || !d.generated) { syncEl.textContent = "PENDING"; return; }
  const age = Date.now() - Date.parse(d.generated);
  syncEl.textContent = timeAgo(d.generated);
  syncEl.classList.toggle("warn", age > STALE_AFTER_MS);
  document.querySelector(".led").classList.toggle("warn", age > STALE_AFTER_MS);
}

function tickClock() {
  const now = new Date();
  const p = (n) => String(n).padStart(2, "0");
  $("clockTime").firstChild.nodeValue = `${p(now.getHours())}:${p(now.getMinutes())}`;
  $("clockSec").textContent = `:${p(now.getSeconds())}`;
  $("clockDate").textContent = now
    .toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short", year: "numeric" })
    .toUpperCase()
    .replace(/,/g, "");
  $("clockUtc").textContent = `UTC ${p(now.getUTCHours())}:${p(now.getUTCMinutes())}`;
}

// ------------------------------------------------------------ helpers

function timeAgo(iso) {
  if (!iso) return "UNDATED";
  const mins = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
  if (mins < 1) return "JUST NOW";
  if (mins < 60) return `${mins}M AGO`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs}H AGO`;
  return `${Math.round(hrs / 24)}D AGO`;
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; }
}

function cancelAnimations() {
  state.anim.forEach((cancel) => cancel());
  state.anim = [];
}

/** "Decrypt" text into place: characters churn, then lock in left to right. */
function scrambleIn(node, text, duration) {
  if (FLAGS.has("still")) { node.textContent = text; return; }
  const start = performance.now();
  const lockAt = [...text].map((_, i) => (i / text.length) * duration * 0.75 + Math.random() * duration * 0.25);
  let raf = 0;
  const frame = (t) => {
    const elapsed = t - start;
    let out = "";
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (ch === " " || elapsed >= lockAt[i]) out += ch;
      else out += SCRAMBLE[(Math.random() * SCRAMBLE.length) | 0];
    }
    node.textContent = out;
    if (elapsed < duration) raf = requestAnimationFrame(frame);
    else node.textContent = text;
  };
  raf = requestAnimationFrame(frame);
  state.anim.push(() => { cancelAnimationFrame(raf); node.textContent = text; });
}

/** Type text out character by character. */
function typeOut(node, text, totalMs) {
  if (FLAGS.has("still")) { node.textContent = text; return; }
  const step = Math.max(8, Math.min(28, totalMs / Math.max(text.length, 1)));
  let i = 0;
  node.textContent = "";
  const id = setInterval(() => {
    i = Math.min(text.length, i + 1 + (step < 10 ? 1 : 0));
    node.textContent = text.slice(0, i);
    if (i >= text.length) clearInterval(id);
  }, step);
  state.anim.push(() => { clearInterval(id); node.textContent = text; });
}

function renderQr(url) {
  const box = $("qr");
  box.textContent = "";
  if (!url || typeof qrcode !== "function") return;
  const qr = qrcode(0, "M");
  qr.addData(url);
  qr.make();
  const n = qr.getModuleCount();
  const quiet = 2;
  const size = n + quiet * 2;
  let d = "";
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (qr.isDark(r, c)) d += `M${c + quiet} ${r + quiet}h1v1h-1z`;
    }
  }
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
  svg.setAttribute("shape-rendering", "crispEdges");
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", d);
  path.setAttribute("fill", "#03070a");
  svg.append(path);
  box.append(svg);
}

// ------------------------------------------------------------ slides

function nextSlide() {
  clearTimeout(state.slideTimer);
  if (state.pending) { applyData(state.pending); state.pending = null; }
  if (Date.now() - state.startedAt > RELOAD_AFTER_MS) { location.reload(); return; }
  if (!state.deck.length) { showEmpty(); return; }

  state.index = (state.index + 1) % state.deck.length;
  const content = $("storyContent");
  if (FLAGS.has("still")) {
    showArticle(state.deck[state.index]);
    state.slideTimer = setTimeout(nextSlide, state.cfg.slide_seconds * 1000);
    return;
  }
  content.classList.remove("in");
  content.classList.add("out");
  setTimeout(() => {
    content.classList.remove("out");
    showArticle(state.deck[state.index]);
    content.classList.add("in");
  }, 420);
  state.slideTimer = setTimeout(nextSlide, state.cfg.slide_seconds * 1000);
}

function showArticle(a) {
  cancelAnimations();
  const slideMs = state.cfg.slide_seconds * 1000;
  document.body.dataset.pri = a.priority || "GUARDED";

  $("briefIndex").textContent =
    `${String(state.index + 1).padStart(3, "0")}/${String(state.deck.length).padStart(3, "0")}`;
  $("briefSource").textContent = a.source.toUpperCase();
  $("briefAge").textContent = timeAgo(a.published);
  const also = $("briefAlso");
  also.hidden = !(a.also && a.also.length);
  also.textContent = also.hidden ? "" : `CORROBORATED ×${a.also.length + 1} SOURCES`;

  const bars = PRIORITY_BARS[a.priority] || 1;
  document.querySelectorAll(".priority-bars i").forEach((b, i) => b.classList.toggle("on", i < bars));
  $("priorityLabel").textContent = a.priority || "GUARDED";

  const h = $("headline");
  h.classList.toggle("long", a.title.length > 80 && a.title.length <= 115);
  h.classList.toggle("xlong", a.title.length > 115);
  h.dataset.text = a.title;
  scrambleIn(h, a.title, 1100);

  const tags = $("tags");
  tags.textContent = "";
  const chips = [
    ...(a.tags || []).map((t) => ({ text: t, cls: HOT_TAGS.has(t) ? "hot" : WARM_TAGS.has(t) ? "warm" : "" })),
    ...(a.cves || []).map((c) => ({ text: c, cls: "cve" })),
  ].slice(0, 6);
  chips.forEach((c, i) => {
    const t = el("span", `tag ${c.cls}`, c.text);
    t.style.animationDelay = `${0.9 + i * 0.12}s`;
    tags.append(t);
  });

  const summary = a.summary || "No summary provided by the source. Scan the code for the full report.";
  document.querySelector(".summary").classList.toggle("short", summary.length < 150);
  typeOut($("summaryText"), summary, slideMs * 0.3);

  showVisual(a.image);
  renderQr(a.link);
  $("qrUrl").textContent = hostOf(a.link);

  const next = state.deck[(state.index + 1) % state.deck.length];
  $("upNext").textContent = state.deck.length > 1 ? next.title : "--";

  const bar = $("progress");
  bar.classList.remove("run");
  void bar.offsetWidth; // restart the CSS animation
  bar.classList.add("run");

  // An occasional chromatic glitch while the brief is on screen.
  const glitchAt = [slideMs * 0.35, slideMs * 0.7];
  glitchAt.forEach((ms) => {
    const id = setTimeout(() => {
      h.classList.add("glitch");
      setTimeout(() => h.classList.remove("glitch"), 360);
    }, ms);
    state.anim.push(() => clearTimeout(id));
  });
}

function showVisual(src) {
  const fig = $("visual");
  const body = document.querySelector(".story-body");
  const img = $("visualImg");
  img.classList.remove("loaded");
  img.onload = null;
  img.onerror = null;
  if (!src) {
    fig.hidden = true;
    body.classList.remove("with-visual");
    img.removeAttribute("src");
    return;
  }
  fig.hidden = false;
  body.classList.add("with-visual");
  $("visualHost").textContent = hostOf(src) || "--";
  img.onload = () => img.classList.add("loaded");
  img.onerror = () => { fig.hidden = true; body.classList.remove("with-visual"); };
  img.src = src;
}

function showEmpty() {
  cancelAnimations();
  document.body.dataset.pri = "ELEVATED";
  $("headline").textContent = "AWAITING FIRST SYNC";
  $("summaryText").textContent =
    "No briefs yet. The fetcher retries automatically; check the network connection if this persists.";
  $("tags").textContent = "";
  showVisual("");
  renderQr("");
  state.slideTimer = setTimeout(async () => { await poll(); if (state.deck.length) nextSlide(); else showEmpty(); }, 15000);
}

// ------------------------------------------------------------ KEV panel

function renderKev() {
  const kev = state.data && state.data.kev;
  const list = $("kevList");
  list.textContent = "";
  if (!kev || !kev.items || !kev.items.length) {
    $("kevTotal").textContent = "----";
    list.append(el("li", "kev-item", "KEV catalog unavailable"));
    return;
  }
  $("kevTotal").textContent = Number(kev.total).toLocaleString("en-US");
  const today = new Date();
  kev.items.forEach((v) => {
    const li = el("li", "kev-item");
    const row = el("div", "kev-row");
    row.append(el("span", "kev-cve", v.cve));
    const ageDays = (today - Date.parse(v.added + "T00:00:00")) / 86400000;
    if (ageDays < 3) row.append(el("span", "kev-badge", "NEW"));
    if (v.ransomware) row.append(el("span", "kev-badge ransom", "RANSOMWARE"));
    row.append(el("span", "kev-date", `+${v.added.slice(5)}`));
    li.append(row);
    li.append(el("div", "kev-product", `${v.vendor} · ${v.product}`));
    // "Apache Axis Unsafe Reflection Vulnerability" -> "Unsafe Reflection Vulnerability"
    let kind = v.name;
    [v.vendor, v.product].forEach((w) => { if (w) kind = kind.replace(w, ""); });
    li.append(el("div", "kev-name", kind.trim() || v.name));
    list.append(li);
  });
  requestAnimationFrame(fitKev);
}

/** Hide KEV entries that would be cut off at the bottom (small or odd-shaped screens). */
function fitKev() {
  const list = $("kevList");
  const items = [...list.children];
  items.forEach((i) => { i.hidden = false; });
  const bottom = list.getBoundingClientRect().bottom;
  items.forEach((i) => { if (i.getBoundingClientRect().bottom > bottom + 1) i.hidden = true; });
}

function cycleKev() {
  const items = [...document.querySelectorAll("#kevList .kev-item")].filter((i) => !i.hidden);
  if (!items.length) return;
  const cur = items.findIndex((i) => i.classList.contains("active"));
  items.forEach((i) => i.classList.remove("active"));
  items[(cur + 1) % items.length].classList.add("active");
}

// ------------------------------------------------------------ ticker

function renderTicker() {
  const move = $("tickerMove");
  move.textContent = "";
  const items = state.deck.slice(0, 30);
  if (!items.length) return;
  // Two identical copies; the animation scrolls exactly one copy's width, so it loops seamlessly.
  for (let copy = 0; copy < 2; copy++) {
    items.forEach((a) => {
      const span = el("span", "ticker-item");
      span.append(el("span", "src", `[${a.source_short}]`), a.title);
      move.append(span);
    });
  }
  requestAnimationFrame(() => {
    const pxPerSec = (window.innerHeight / 1080) * 110;
    move.style.setProperty("--ticker-s", `${(move.scrollWidth / 2 / pxPerSec).toFixed(1)}s`);
  });
}

// ------------------------------------------------------------ matrix rain

function startRain() {
  const canvas = $("rain");
  if (!state.cfg.matrix_rain) { canvas.remove(); return; }
  const ctx = canvas.getContext("2d");
  const glyphs = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉ0123456789ABCDEF<>{}[]#$";
  // Render at quarter resolution and let CSS scale it up: cheap on the Pi's GPU.
  const scale = 0.5;
  let cols = [];
  let cell = 16;
  const resize = () => {
    canvas.width = Math.round(window.innerWidth * scale);
    canvas.height = Math.round(window.innerHeight * scale);
    cell = Math.max(10, Math.round(canvas.height / 54));
    cols = Array.from({ length: Math.ceil(canvas.width / cell) }, () => Math.random() * -canvas.height / cell);
    ctx.fillStyle = "#03070a";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  };
  resize();
  window.addEventListener("resize", resize);
  let last = 0;
  const draw = (t) => {
    requestAnimationFrame(draw);
    if (t - last < 66) return; // ~15 fps is plenty for a background
    last = t;
    ctx.fillStyle = "rgba(3, 7, 10, 0.12)";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.font = `${cell}px "JetBrains Mono", monospace`;
    for (let i = 0; i < cols.length; i++) {
      const y = cols[i] * cell;
      const ch = glyphs[(Math.random() * glyphs.length) | 0];
      ctx.fillStyle = Math.random() < 0.03 ? "#dffcf1" : "#00ffa3";
      ctx.fillText(ch, i * cell, y);
      if (y > canvas.height && Math.random() > 0.975) cols[i] = 0;
      else cols[i] += 1;
    }
  };
  requestAnimationFrame(draw);
}

// ------------------------------------------------------------ boot

async function boot() {
  if (FLAGS.has("noboot")) {
    try { applyData(await loadNews()); } catch { /* showEmpty handles it */ }
    if (FLAGS.has("slide")) state.index = Number(FLAGS.get("slide")) - 2;
    startRain();
    $("boot").remove();
    nextSlide();
    return;
  }
  const log = $("bootLog");
  const line = (text, cls) => {
    const span = el("span", cls || "", text + "\n");
    log.append(span);
  };
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  // Fetch first (it's local and instant) so the title on the boot screen is the configured one.
  let data = null;
  try { data = await loadNews(); } catch { /* reported below */ }
  const title = (data && data.display && data.display.title) || DEFAULTS.title;

  line(title, "big");
  line("threat intelligence display // v1.0", "dim");
  line("");
  await wait(500);
  line("> initialising display subsystem ........ [ OK ]", "ok");
  await wait(300);
  line(`> connecting to feed aggregator ......... ${data ? "[ OK ]" : "[FAIL]"}`, data ? "ok" : "warn");
  await wait(300);

  if (data) {
    for (const s of data.sources || []) {
      const name = s.name.padEnd(28, ".");
      line(`  ${name} ${s.ok ? `${String(s.count).padStart(2)} briefs` : "UNREACHABLE"}`, s.ok ? "ok" : "warn");
      await wait(90);
    }
    if (data.kev) line(`  ${"CISA KEV catalog".padEnd(28, ".")} ${data.kev.total} entries`, "ok");
    await wait(250);
    line("");
    line(`> ${(data.articles || []).length} unique briefs after correlation`, "ok");
    applyData(data);
  }
  await wait(250);
  line("> engaging live feed_", "ok");
  startRain();
  await wait(900);
  $("boot").classList.add("done");
  nextSlide();
}

// ------------------------------------------------------------ start

tickClock();
setInterval(tickClock, 1000);
setInterval(updateSyncAge, 30000);
setInterval(cycleKev, 4000);
setInterval(poll, POLL_MS);
window.addEventListener("resize", () => { fitKev(); renderTicker(); });
// Burn-in guard: drift the whole layout a few pixels every few minutes.
setInterval(() => {
  const r = () => Math.round(Math.random() * 8 - 4);
  $("app").style.transform = `translate(${r()}px, ${r()}px)`;
}, 3 * 60 * 1000);

boot();
