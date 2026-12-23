import { chartTools } from './chart-tools.js';
const state = {
  catalog: null,
  symbol: "NIFTY",
  interval: "5m",
  autoRefresh: true,
  timer: null,
  receivedAt: 0,
  data: null,
  markers: [],
  hoverIdx: null,
  reqId: 0,
  controller: null,
  backtest: null,
};

const $ = (id) => document.getElementById(id);

function fmtPrice(v, decimals = 2, currency = "INR") {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const prefix = currency === "INR" ? "₹" : "$";
  return prefix + Number(v).toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

function fmtSignedPct(v) {
  const num = Number(v || 0);
  const clean = Math.abs(num) < 0.005 ? 0 : num;
  return `${clean > 0 ? "+" : ""}${clean.toFixed(2)}%`;
}

function setLoadingHeader(item) {
  if (!item) return;
  $("symLabel").textContent = item.label;
  $("symGroup").textContent = item.group;
  $("symHours").textContent = item.hours;
  $("lastPrice").textContent = "Loading…";
  $("priceChange").textContent = "—";
  $("priceChange").className = "price-change";
  $("sHigh").textContent = "—";
  $("sLow").textContent = "—";
  $("sSource").textContent = "—";
  $("sUpdated").textContent = "—";
}

function fmtTime(iso, interval) {
  if (!iso) return "";
  if (interval === "1d") return iso.slice(0, 10);
  const d = iso.slice(5, 10);
  const hm = iso.slice(11, 16);
  return `${d} ${hm}`;
}

function renderPicker() {
  const host = $("marketPicker");
  host.innerHTML = "";
  const groups = {};
  for (const item of state.catalog.instruments) {
    (groups[item.group] ||= []).push(item);
  }
  for (const [groupName, items] of Object.entries(groups)) {
    const g = document.createElement("div");
    g.className = "picker-group";
    const lbl = document.createElement("span");
    lbl.className = "picker-label";
    lbl.textContent = groupName;
    g.appendChild(lbl);
    for (const item of items) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sym-btn" + (item.symbol === state.symbol ? " active" : "");
      btn.textContent = item.label;
      btn.addEventListener("click", () => {
        state.symbol = item.symbol;
        $("btCapital").value = item.default_capital;
        renderCapChips(item.currency);
        if (item.provider === "yahoo" && state.interval === "1m") state.interval = "5m";
        renderPicker();
        renderTimeframes();
        setupTimer();
        loadCandles();
      });
      g.appendChild(btn);
    }
    host.appendChild(g);
  }
}

function renderTimeframes() {
  const meta = state.catalog.instruments.find((i) => i.symbol === state.symbol);
  const tfs = meta && meta.provider !== "yahoo" ? ["1m", "5m", "15m", "1h", "1d"] : ["5m", "15m", "1h", "1d"];
  const host = $("tfGroup");
  host.innerHTML = "";
  for (const tf of tfs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = tf.toUpperCase();
    btn.setAttribute("aria-pressed", String(tf === state.interval));
    if (tf === state.interval) btn.className = "active";
    btn.addEventListener("click", () => {
      state.interval = tf;
      renderTimeframes();
      loadCandles();
    });
    host.appendChild(btn);
  }
}

function renderStrategies() {
  const sel = $("btStrategy");
  sel.innerHTML = "";
  for (const s of state.catalog.strategies) {
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = s.label;
    sel.appendChild(opt);
  }
  const updateBlurb = () => {
    const cur = state.catalog.strategies.find((s) => s.id === sel.value);
    $("strategyBlurb").textContent = cur ? cur.blurb : "";
  };
  sel.addEventListener("change", updateBlurb);
  updateBlurb();
}

function renderCapChips(currency) {
  const presets = currency === "INR" ? [10000, 50000, 100000] : [1000, 5000, 10000];
  const sym = currency === "INR" ? "₹" : "$";
  const host = $("capChips");
  host.innerHTML = "";
  for (const val of presets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cap-chip";
    btn.textContent = `${sym}${val.toLocaleString("en-IN")}`;
    btn.addEventListener("click", () => {
      $("btCapital").value = val;
      clearResult();
    });
    host.appendChild(btn);
  }
}

function clearResult() {
  state.backtest?.abort();
  state.backtest = null;
  state.markers = [];
  $("btResult").hidden = true;
  $("btError").hidden = true;
  $("runBtBtn").disabled = !state.data?.closed_bars;
  $("runBtBtn").textContent = "Run backtest";
  drawChart();
}

function resetChart() {
  state.data = null;
  liveView.coordinates(null);
  state.hoverIdx = null;
  $("chartTooltip").hidden = true;
  $("liveCanvas").getContext("2d").clearRect(0, 0, $("liveCanvas").width, $("liveCanvas").height);
  setLoadingHeader(state.catalog.instruments.find((i) => i.symbol === state.symbol));
  clearResult();
}

async function readResponse(res, fallback) {
  const data = await res.json().catch(() => null);
  if (!res.ok || !data) throw new Error(data?.error || fallback);
  return data;
}

async function loadCandles() {
  $("wicklineLive").href = "/wickline/#" + new URLSearchParams({
    s: "STRATA:" + state.symbol, tf: state.interval,
  });
  if (state.data?.symbol !== state.symbol || state.data?.interval !== state.interval) {
    resetChart();
    $("noticeBanner").hidden = true;
    setFeedStatus("DISCONNECTED");
  }
  if (state.controller) state.controller.abort();
  state.controller = new AbortController();
  const myReq = ++state.reqId;
  try {
    const res = await fetch(
      `/api/live/candles?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}`,
      { signal: state.controller.signal }
    );
    const data = await readResponse(res, "Market data unavailable. Please refresh.");
    if (myReq !== state.reqId) return;
    const previous = state.data;
    state.data = data;
    state.receivedAt = performance.now();
    // A tick within the forming candle does not change a completed-bar replay.
    if (!previous || previous.source !== data.source ||
        JSON.stringify(previous.candles.slice(0, previous.closed_bars)) !==
        JSON.stringify(data.candles.slice(0, data.closed_bars))) {
      clearResult();
    }
    state.hoverIdx = null;
    $("chartTooltip").hidden = true;

    $("symLabel").textContent = data.label;
    $("symGroup").textContent = data.group;
    $("symHours").textContent = data.hours;
    $("lastPrice").textContent = fmtPrice(data.last_price, data.decimals, data.currency);

    $("runBtBtn").disabled = !data.closed_bars || Boolean(state.backtest);
    const up = data.change >= 0;
    const chEl = $("priceChange");
    chEl.className = "price-change " + (up ? "up" : "down");
    chEl.textContent = data.change == null ? "—" : `${up ? "▲" : "▼"} ${up ? "+" : ""}${data.change.toFixed(data.decimals)} (${up ? "+" : ""}${data.change_pct.toFixed(2)}%)`;

    $("sHigh").textContent = fmtPrice(data.session_high, data.decimals, data.currency);
    $("sLow").textContent = fmtPrice(data.session_low, data.decimals, data.currency);
    $("sSource").textContent = data.source;
    $("sUpdated").textContent = data.updated_at ?? "—";

    refreshFeedStatus();

    const notice = $("noticeBanner");
    if (data.notice) {
      notice.textContent = data.notice;
      notice.hidden = false;
    } else {
      notice.hidden = true;
    }
    drawChart();
  } catch (err) {
    if (err.name === "AbortError" || myReq !== state.reqId) return;
    resetChart();
    $("lastPrice").textContent = "—";
    setFeedStatus("DISCONNECTED");
    $("noticeBanner").textContent = err.message;
    $("noticeBanner").hidden = false;
  }
}

const liveView = chartTools($("liveCanvas"), drawChart);

function drawChart() {
  const data = state.data;
  if (!data || !data.candles.length) return;
  const canvas = $("liveCanvas");
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(rect.width * dpr);
  canvas.height = Math.max(240, Math.floor(rect.height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);

  const W = rect.width;
  const H = rect.height;
  const padL = 10, padR = 74, padT = 16, padB = 28;
  const volH = 54;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB - volH;
  const [start, end] = liveView.range(data.candles.length, data.symbol, data.symbol + data.interval, { retainDrawings: true });
  const candles = data.candles.slice(start, end);
  const n = candles.length;

  let lo = Math.min(...candles.map((c) => c.l));
  let hi = Math.max(...candles.map((c) => c.h));
  const span = hi - lo || hi * 0.01 || 1;
  lo -= span * 0.08;
  hi += span * 0.08;
  const maxVol = Math.max(1, ...candles.map((c) => c.v || 0));

  const xOf = (i) => padL + ((i + 0.5) / n) * plotW;
  const yOf = (p) => padT + (1 - (p - lo) / (hi - lo)) * plotH;
  liveView.coordinates({
    width: W, height: H, left: padL, right: W - padR, top: padT, bottom: padT + plotH,
    x: (i) => xOf(i - start), y: yOf, value: (y) => hi - (y - padT) / plotH * (hi - lo),
    keys: data.candles.map((c) => Date.parse(
      c.t.length === 10 ? c.t + "T00:00:00+05:30" :
        /(?:Z|[+-]\d{2}:\d{2})$/.test(c.t) ? c.t : c.t + "+05:30",
    )),
  });
  const step = plotW / n;
  const bodyW = Math.max(2, Math.min(11, step * 0.68));

  ctx.clearRect(0, 0, W, H);

  // Horizontal grid + price labels
  ctx.strokeStyle = "#e8edf2";
  ctx.fillStyle = "#6d7889";
  ctx.font = "11px Inter, Arial, sans-serif";
  ctx.lineWidth = 1;
  for (let g = 0; g <= 4; g++) {
    const val = lo + (g / 4) * (hi - lo);
    const y = yOf(val);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(W - padR, y);
    ctx.stroke();
    ctx.fillText(val.toFixed(data.decimals), W - padR + 6, y + 4);
  }

  // Volume bars
  const volTop = padT + plotH + 6;
  for (let i = 0; i < n; i++) {
    const c = candles[i];
    const h = ((c.v || 0) / maxVol) * (volH - 6);
    ctx.fillStyle = c.c >= c.o ? "rgba(0,133,104,0.22)" : "rgba(217,70,87,0.22)";
    ctx.fillRect(xOf(i) - bodyW / 2, volTop + (volH - 6) - h, bodyW, Math.max(1, h));
  }

  // Candlesticks
  for (let i = 0; i < n; i++) {
    const c = candles[i];
    const x = xOf(i);
    const up = c.c >= c.o;
    const color = up ? "#008568" : "#d94657";
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(x, yOf(c.h));
    ctx.lineTo(x, yOf(c.l));
    ctx.stroke();
    const yO = yOf(c.o);
    const yC = yOf(c.c);
    const top = Math.min(yO, yC);
    const bh = Math.max(1.5, Math.abs(yC - yO));
    ctx.fillRect(x - bodyW / 2, top, bodyW, bh);
  }

  // EMA overlays
  if ($("showEma").checked) {
    const drawLine = (arr, color) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let started = false;
      for (let i = 0; i < arr.length; i++) {
        if (arr[i] == null) continue;
        const x = xOf(i), y = yOf(arr[i]);
        if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
      }
      ctx.stroke();
    };
    drawLine(data.ema_fast.slice(start, end), "#2563eb");
    drawLine(data.ema_slow.slice(start, end), "#d97706");
  }

  // Last price dashed line + pill
  const lastY = yOf(candles[n - 1].c);
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "#18243366";
  ctx.beginPath();
  ctx.moveTo(padL, lastY);
  ctx.lineTo(W - padR, lastY);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "#182433";
  ctx.fillRect(W - padR + 2, lastY - 9, padR - 4, 18);
  ctx.fillStyle = "#fff";
  ctx.fillText(candles[n - 1].c.toFixed(data.decimals), W - padR + 6, lastY + 4);

  // Time axis labels
  ctx.fillStyle = "#6d7889";
  const stepLbl = Math.ceil(n / Math.max(1, Math.floor(plotW / 88)));
  for (let i = 0; i < n; i += stepLbl) {
    ctx.fillText(fmtTime(candles[i].t, data.interval), Math.max(0, xOf(i) - 24), H - 8);
  }

  // Trade markers from quick backtest
  if (state.markers.length) {
    const idxByT = new Map();
    candles.forEach((c, idx) => idxByT.set(c.t.slice(0, 19), idx));
    for (const m of state.markers) {
      const idx = idxByT.get((m.t || "").slice(0, 19));
      if (idx == null) continue;
      const x = xOf(idx);
      const y = yOf(m.side === "BUY" ? candles[idx].l : candles[idx].h) + (m.side === "BUY" ? 11 : -11);
      ctx.fillStyle = m.side === "BUY" ? "#008568" : "#d94657";
      ctx.beginPath();
      ctx.arc(x, y, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  }

  // Crosshair
  if (state.hoverIdx != null && state.hoverIdx >= start && state.hoverIdx < end) {
    const x = xOf(state.hoverIdx - start);
    ctx.strokeStyle = "#18243344";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, padT);
    ctx.lineTo(x, H - padB);
    ctx.stroke();
  }
}

async function runQuickBacktest() {
  if (!state.data) return;
  clearResult();
  const capital = $("btCapital").valueAsNumber;
  if (!Number.isFinite(capital) || capital < 100 || capital > 1e10) {
    $("btError").textContent = "Starting capital must be between 100 and 10,000,000,000.";
    $("btError").hidden = false;
    return;
  }
  const controller = new AbortController();
  state.backtest = controller;
  const btn = $("runBtBtn");
  btn.disabled = true;
  btn.textContent = "Running…";
  try {
    const strategy = $("btStrategy").value;
    const params = new URLSearchParams({
      symbol: state.symbol, interval: state.interval, strategy, capital,
      snapshot: state.data.snapshot,
    });
    const res = await fetch(`/api/live/backtest?${params}`, { signal: controller.signal });
    const data = await readResponse(res, "Backtest unavailable. Please retry.");
    if (controller.signal.aborted) return;
    state.markers = data.markers || [];

    const detail = $("btPlain");
    detail.hidden = data.stats.trades > 0;
    detail.textContent = data.stats.trades ? "" : data.verdict;
    const sym = data.currency_symbol;
    $("btNet").textContent = `${data.stats.net >= 0 ? "+" : ""}${sym}${data.stats.net.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
    $("btPct").textContent = fmtSignedPct(data.stats.pct);
    $("btWin").textContent = data.stats.win == null ? "—" : `${data.stats.win.toFixed(1)}%`;
    $("btDd").textContent = `−${data.stats.dd.toFixed(2)}%`;
    $("btTrades").textContent = data.stats.trades;
    $("btBars").textContent = data.bars;
    $("btResult").hidden = false;
    drawChart();
  } catch (err) {
    if (controller.signal.aborted) return;
    $("btError").textContent = err.message;
    $("btError").hidden = false;
  } finally {
    if (state.backtest === controller) {
      state.backtest = null;
      btn.disabled = false;
      btn.textContent = "Run backtest";
    }
  }
}

function setFeedStatus(status) {
  $("liveBadge").className = "pill live-pill" + (status === "LIVE" ? "" : " paused");
  $("liveBadgeText").textContent = status;
}

function refreshFeedStatus() {
  const data = state.data;
  if (!data) return;
  const status = data.data_status ?? (data.is_live ? "LIVE" : "STALE");
  const age = (performance.now() - state.receivedAt) / 1000 + (data.stream_age ?? 0);
  setFeedStatus(status === "LIVE" && age >= 60 ? "STALE" : status);
}

function setupTimer() {
  if (state.timer) clearInterval(state.timer);
  const venue = state.catalog.instruments.find((item) => item.symbol === state.symbol).provider;
  const seconds = venue === "kraken" ? 2 : 15;
  $("toggleAuto").textContent = state.autoRefresh ? `Auto-refresh: ON (${seconds}s)` : "Auto-refresh: PAUSED";
  if (state.autoRefresh) state.timer = setInterval(loadCandles, seconds * 1000);
}

async function init() {
  const res = await fetch("/api/live/catalog");
  state.catalog = await readResponse(res, "Could not load markets. Please refresh.");
  const params = new URLSearchParams(location.search);
  const selected = state.catalog.instruments.find((i) => i.symbol === params.get("symbol")) ||
    state.catalog.instruments.find((i) => i.symbol === state.symbol);
  state.symbol = selected.symbol;
  const interval = params.get("interval");
  if (["5m", "15m", "1h", "1d"].includes(interval) ||
      (interval === "1m" && selected.provider !== "yahoo")) state.interval = interval;
  renderPicker();
  renderTimeframes();
  renderStrategies();
  renderCapChips(selected.currency);
  $("btCapital").value = selected.default_capital;

  $("refreshBtn").addEventListener("click", loadCandles);
  $("showEma").addEventListener("change", drawChart);
  $("runBtBtn").addEventListener("click", runQuickBacktest);
  $("clearMarkers").addEventListener("click", clearResult);
  $("btStrategy").addEventListener("change", clearResult);
  $("btCapital").addEventListener("input", clearResult);
  $("toggleGuide").addEventListener("click", () => {
    $("beginnerGuide").hidden = !$("beginnerGuide").hidden;
  });
  $("toggleAuto").addEventListener("click", () => {
    state.autoRefresh = !state.autoRefresh;
    $("toggleAuto").classList.toggle("active-toggle", state.autoRefresh);
    setupTimer();
  });

  const canvas = $("liveCanvas");
  canvas.addEventListener("pointermove", (e) => {
    if (!state.data || !state.data.candles.length) return;
    const rect = canvas.getBoundingClientRect();
    const plotW = rect.width - 10 - 74;
    const relX = e.clientX - rect.left - 10;
    const [start, end] = liveView.visible();
    const idx = start + Math.floor((relX / plotW) * (end - start));
    if (idx >= start && idx < end) {
      state.hoverIdx = idx;
      const c = state.data.candles[idx];
      const d = state.data.decimals;
      const tip = $("chartTooltip");
      tip.innerHTML = `<b>${fmtTime(c.t, state.data.interval)}${idx >= state.data.closed_bars ? " · Forming" : ""}</b><br/>O ${c.o.toFixed(d)} · H ${c.h.toFixed(d)}<br/>L ${c.l.toFixed(d)} · C ${c.c.toFixed(d)}`;
      tip.hidden = false;
      drawChart();
    }
  });
  canvas.addEventListener("mouseleave", () => {
    state.hoverIdx = null;
    $("chartTooltip").hidden = true;
    drawChart();
  });
  window.addEventListener("resize", drawChart);

  await loadCandles();
  setupTimer();
  setInterval(refreshFeedStatus, 1000);
}

init().catch((err) => {
  setFeedStatus("DISCONNECTED");
  $("noticeBanner").textContent = err.message;
  $("noticeBanner").hidden = false;
  $("refreshBtn").onclick = () => location.reload();
});
