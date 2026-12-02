// The block map: every tax block coloured by the selected KPI or feature (from /api/map/values), zoomable, with a card for a clicked block.
// Uses MapLibre with no basemap: the gaps between blocks are the streets. Card charts reuse the drawing helpers in visuals.js.

(() => {
  const $ = (id) => document.getElementById(id);
  const els = {layer: $("layer"), mode: $("mode"), refreshed: $("refreshed"), legend: $("legend"), card: $("card"), message: $("map-message"),
               panel: $("chat-panel"), open: $("chat-open"), close: $("chat-close")};
  const state = {meta: null, layer: null, mode: "recent", values: null, selected: null, map: null, ids: null, ready: false, request: 0};
  const MONTH_DAY = {month: "short", day: "numeric"};

  async function getJSON(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `request failed (${r.status})`);
    return r.json();
  }

  function day(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString(undefined, MONTH_DAY);
  }

  function showMessage(text) {
    els.message.textContent = text;
    els.message.hidden = false;
  }

  function decode(shapes) {
    const [x0, y0] = shapes.origin, k = shapes.scale;
    const features = shapes.shapes.map((polygons, i) => ({
      type: "Feature",
      id: i,
      properties: {},
      geometry: {
        type: "MultiPolygon",
        coordinates: polygons.map((rings) => rings.map((flat) => {
          const ring = [];
          let x = 0, y = 0;
          for (let j = 0; j < flat.length; j += 2) {
            x += flat[j];
            y += flat[j + 1];
            ring.push([x0 + x / k, y0 + y / k]);
          }
          return ring;
        })),
      },
    }));
    return {type: "FeatureCollection", features};
  }

  function layerInfo(id) {
    return state.meta.layers.find((l) => l.id === id);
  }

  function valueLabel(i) {
    const v = state.values.values[i], unit = state.values.unit;
    if (v === null || v === undefined) return "not measured";
    if (unit === "calls") return `${v} call${v === 1 ? "" : "s"}`;
    if (unit === "change") return v === 0 ? "no change" : `${v > 0 ? "+" : "−"}${Math.abs(v)} call${Math.abs(v) === 1 ? "" : "s"} against the 4 weeks before`;
    if (unit === "%") return `${v < 0.1 ? "under 0.1" : v < 10 ? v.toFixed(1) : Math.round(v)}% chance`;
    if (unit === "share") return `${(v * 100).toFixed(v < 0.1 ? 1 : 0)}%`;
    return `${fmt(v)} ${unit}`.trim();
  }

  function renderLegend() {
    const v = state.values;
    els.legend.innerHTML = "";
    const title = document.createElement("div");
    title.className = "legend-title";
    title.textContent = v.title;
    els.legend.appendChild(title);
    if (v.window) {
      const sub = document.createElement("div");
      sub.className = "legend-sub";
      sub.textContent = `${day(v.window[0])} to ${day(v.window[1])}` + (["calls", "change", "%", "share", ""].includes(v.unit) ? "" : ` · ${v.unit}`);
      els.legend.appendChild(sub);
    }
    const rows = [...v.legend];
    if (v.classes.some((c) => c === -1)) rows.push({color: state.meta.no_data_color, label: "Not measured"});
    for (const r of rows) {
      const row = document.createElement("div");
      row.className = "legend-row";
      const sw = document.createElement("span");
      sw.className = "legend-swatch";
      sw.style.background = r.color;
      const label = document.createElement("span");
      label.textContent = r.label;
      row.append(sw, label);
      els.legend.appendChild(row);
    }
    if (v.note) {
      const note = document.createElement("div");
      note.className = "legend-note";
      note.textContent = v.note;
      els.legend.appendChild(note);
    }
  }

  function paint() {
    if (!state.ready || !state.values) return;
    const v = state.values, map = state.map;
    const match = ["match", ["coalesce", ["feature-state", "c"], -1]];
    v.colors.forEach((color, i) => match.push(i, color));
    match.push(state.meta.no_data_color);
    map.setPaintProperty("blocks-fill", "fill-color", match);
    v.classes.forEach((c, i) => map.setFeatureState({source: "blocks", id: i}, {c}));
  }

  async function loadValues() {
    const ticket = ++state.request;
    const info = layerInfo(state.layer);
    const mode = info.kind === "kpi" ? state.mode : "recent";
    const v = await getJSON(`/api/map/values?layer=${encodeURIComponent(state.layer)}&mode=${mode}`);
    if (ticket !== state.request) return;
    if (v.shapes_version !== state.meta.shapes_version) {
      window.location.reload();
      return;
    }
    state.values = v;
    renderLegend();
    paint();
    if (state.selected !== null) openCard(state.selected);
  }

  function setLayer(id) {
    state.layer = id;
    const info = layerInfo(id);
    els.mode.hidden = info.kind !== "kpi";
    loadValues().catch((e) => showMessage(`The map data couldn't load: ${e.message}`));
  }

  function setMode(mode) {
    state.mode = mode;
    for (const b of els.mode.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
    loadValues().catch((e) => showMessage(`The map data couldn't load: ${e.message}`));
  }

  function chartHolder(card) {
    const holder = document.createElement("div");
    holder.className = "card-chart";
    card.appendChild(holder);
    return holder;
  }

  function drawWhenSized(holder, draw) {
    let last = 0;
    new ResizeObserver(() => {
      const W = Math.floor(holder.clientWidth);
      if (!W || W === last) return;
      last = W;
      holder.innerHTML = "";
      draw(svgEl("svg", {width: W, role: "img"}, holder), W);
    }).observe(holder);
  }

  function drawKpiCard(svg, c, W) {
    const m = {top: 30, right: 40, bottom: 24, left: 30}, H = 190;
    svg.setAttribute("height", H);
    svg.setAttribute("aria-label", `${c.layer_name} on the block: calls per week and the chance of a call`);
    const iw = W - m.left - m.right, ih = H - m.top - m.bottom, n = c.weeks.length;
    const x = (i) => m.left + (n === 1 ? iw / 2 : (i * iw) / (n - 1));
    const callTop = niceMax(Math.max(1, ...c.calls.filter((v) => v !== null)));
    const chanceTop = Math.min(100, niceMax(Math.max(1, ...c.chance.filter((v) => v !== null))));
    const yc = (v) => m.top + ih - (v / callTop) * ih, yp = (v) => m.top + ih - (v / chanceTop) * ih;
    for (const g of [0, 0.5, 1]) {
      svgEl("line", {x1: m.left, x2: m.left + iw, y1: m.top + ih - g * ih, y2: m.top + ih - g * ih, stroke: COLORS.grid}, svg);
      text(svg, m.left - 6, m.top + ih - g * ih + 4, fmt(callTop * g), {"text-anchor": "end", fill: COLORS.blue, "font-size": 11});
      text(svg, m.left + iw + 6, m.top + ih - g * ih + 4, `${fmt(chanceTop * g)}%`, {fill: COLORS.orange, "font-size": 11});
    }
    const split = c.weeks.indexOf(c.first_future_week);
    if (split > 0) {
      const xs = (x(split - 1) + x(split)) / 2;
      svgEl("line", {x1: xs, x2: xs, y1: m.top - 4, y2: m.top + ih, stroke: COLORS.grey, "stroke-dasharray": "3 3"}, svg);
      text(svg, xs + 4, m.top + 8, "next 28 days", {fill: COLORS.muted, "font-size": 10.5});
    }
    const path = (vals, y) => {
      let d = "", pen = false;
      vals.forEach((v, i) => {
        if (v === null) { pen = false; return; }
        d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
        pen = true;
      });
      return d;
    };
    svgEl("path", {d: path(c.chance, yp), fill: "none", stroke: COLORS.orange, "stroke-width": 2, "stroke-dasharray": "5 4", "stroke-linecap": "round"}, svg);
    svgEl("path", {d: path(c.calls, yc), fill: "none", stroke: COLORS.blue, "stroke-width": 2.5, "stroke-linejoin": "round"}, svg);
    c.weeks.forEach((w, i) => {
      const label = `Week of ${periodLabel(w, "week")}`;
      if (c.calls[i] !== null) tip(svgEl("circle", {cx: x(i), cy: yc(c.calls[i]), r: 3.5, fill: COLORS.blue}, svg), `${label}: ${fmt(c.calls[i])} calls`);
      if (c.chance[i] !== null) tip(svgEl("circle", {cx: x(i), cy: yp(c.chance[i]), r: 6, fill: "transparent"}, svg), `${label}: ${c.chance[i]}% chance of a call in its 28 days`);
    });
    for (const i of [0, Math.max(0, split - 1), n - 1].filter((v, j, a) => a.indexOf(v) === j)) {
      text(svg, x(i), H - 6, periodLabel(c.weeks[i], "week"), {"text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle", fill: COLORS.muted, "font-size": 11});
    }
    const g = svgEl("g", {}, svg);
    svgEl("line", {x1: 0, x2: 18, y1: 8, y2: 8, stroke: COLORS.blue, "stroke-width": 2.5}, g);
    const a = text(g, 24, 12, "calls per week", {fill: COLORS.muted, "font-size": 11});
    const off = 24 + a.getComputedTextLength() + 16;
    svgEl("line", {x1: off, x2: off + 18, y1: 8, y2: 8, stroke: COLORS.orange, "stroke-width": 2, "stroke-dasharray": "5 4"}, g);
    text(g, off + 24, 12, "chance of a call (28 days)", {fill: COLORS.muted, "font-size": 11});
  }

  function drawFeatureCard(svg, c, W) {
    const vals = c.values;
    drawTrend(svg, {lines: [{name: c.measured_for, values: vals}], x: c.weeks, grain: "week"}, W);
    svg.setAttribute("aria-label", `${c.layer_name}, ${c.measured_for}, by week`);
  }

  function addText(card, cls, content) {
    const el = document.createElement("div");
    el.className = cls;
    el.textContent = content;
    card.appendChild(el);
    return el;
  }

  function renderCard(c) {
    const card = els.card;
    card.innerHTML = "";
    const close = document.createElement("button");
    close.className = "card-close";
    close.type = "button";
    close.setAttribute("aria-label", "Close the block card");
    close.textContent = "×";
    close.addEventListener("click", clearSelection);
    const h = document.createElement("h3");
    h.textContent = c.name;
    card.append(close, h);
    addText(card, "card-sub", `${c.district} · ${c.residential_units.toLocaleString()} homes`);
    if (c.kind === "kpi") {
      addText(card, "card-layer", `${c.layer_name}: the last ${c.weeks.indexOf(c.first_future_week)} weeks and the next 28 days`);
      drawWhenSized(chartHolder(card), (svg, W) => drawKpiCard(svg, c, W));
    } else if (c.kind === "feature") {
      addText(card, "card-layer", `${c.layer_name}, by week (${c.unit})`);
      drawWhenSized(chartHolder(card), (svg, W) => drawFeatureCard(svg, c, W));
      addText(card, "card-note", c.note);
    } else {
      addText(card, "card-layer", c.layer_name);
      if (c.value === null || c.median === null) {
        addText(card, "card-note", `This block: ${c.value_label}. ${c.compare_name}: ${c.median_label || "not measured"}.`);
      } else {
        drawWhenSized(chartHolder(card), (svg, W) => drawPairs(svg, {own: "this block", compare_name: c.compare_name,
          rows: [{name: c.description, value: c.value, compare: c.median, label: c.value_label, compare_label: c.median_label}]}, W));
      }
    }
    const ask = document.createElement("button");
    ask.className = "card-ask";
    ask.type = "button";
    ask.textContent = "Ask Dumpy about this block";
    ask.addEventListener("click", () => {
      const q = $("question");
      q.value = `What's going on at the ${c.name} in ${c.district}?`;
      openChat();
      q.focus();
    });
    card.appendChild(ask);
    card.hidden = false;
  }

  async function openCard(i) {
    state.selected = i;
    state.map.setFilter("blocks-selected", ["==", ["id"], i]);
    const info = layerInfo(state.layer);
    const mode = info.kind === "kpi" ? state.mode : "recent";
    try {
      renderCard(await getJSON(`/api/map/block/${encodeURIComponent(state.ids[i])}?layer=${encodeURIComponent(state.layer)}&mode=${mode}`));
    } catch (e) {
      els.card.hidden = false;
      els.card.textContent = `This block's card couldn't load: ${e.message}`;
    }
  }

  function clearSelection() {
    state.selected = null;
    els.card.hidden = true;
    if (state.ready) state.map.setFilter("blocks-selected", ["==", ["id"], -1]);
  }

  function openChat() {
    els.panel.classList.add("open");
  }

  function buildMap(shapes) {
    const map = new maplibregl.Map({
      container: "map",
      style: {version: 8, sources: {}, layers: [{id: "background", type: "background", paint: {"background-color": "#f6f7fa"}}]},
      center: [-73.94, 40.7],
      zoom: 10,
      minZoom: 9,
      maxZoom: 18,
      maxBounds: [[-74.7, 40.3], [-73.4, 41.1]],
      dragRotate: false,
      pitchWithRotate: false,
      attributionControl: false,
    });
    state.map = map;
    map.touchZoomRotate.disableRotation();
    map.addControl(new maplibregl.NavigationControl({showCompass: false}), "top-left");
    map.addControl(new maplibregl.AttributionControl({compact: true, customAttribution: "Block outlines: NYC Department of Finance"}), "bottom-right");
    const popup = new maplibregl.Popup({closeButton: false, closeOnClick: false, offset: 8});
    map.on("load", () => {
      map.addSource("blocks", {type: "geojson", data: decode(shapes)});
      map.addLayer({id: "blocks-fill", type: "fill", source: "blocks", paint: {"fill-color": state.meta.no_data_color}});
      map.addLayer({id: "blocks-edge", type: "line", source: "blocks", paint: {"line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0, 13, 0.4, 16, 1.2]}});
      map.addLayer({id: "blocks-selected", type: "line", source: "blocks", filter: ["==", ["id"], -1], paint: {"line-color": COLORS.orange, "line-width": 3}});
      state.ready = true;
      paint();
    });
    map.on("mousemove", "blocks-fill", (e) => {
      if (!state.values || !e.features.length) return;
      map.getCanvas().style.cursor = "pointer";
      popup.setLngLat(e.lngLat).setText(valueLabel(e.features[0].id)).addTo(map);
    });
    map.on("mouseleave", "blocks-fill", () => {
      map.getCanvas().style.cursor = "";
      popup.remove();
    });
    map.on("click", "blocks-fill", (e) => {
      if (e.features.length) openCard(e.features[0].id);
    });
    map.on("error", (e) => console.warn("map:", e.error && e.error.message));
  }

  async function init() {
    els.open.addEventListener("click", openChat);
    els.close.addEventListener("click", () => els.panel.classList.remove("open"));
    for (const b of els.mode.querySelectorAll("button")) b.addEventListener("click", () => setMode(b.dataset.mode));
    els.layer.addEventListener("change", () => setLayer(els.layer.value));
    const meta = await getJSON("/api/map/layers");
    state.meta = meta;
    const when = meta.refreshed_at ? new Date(meta.refreshed_at).toLocaleString(undefined, {...MONTH_DAY, hour: "numeric", minute: "2-digit"}) : null;
    els.refreshed.textContent = `Data through ${day(meta.data_end)}` + (when ? ` · refreshed ${when}` : "");
    for (const [kind, label] of Object.entries(meta.groups)) {
      const group = document.createElement("optgroup");
      group.label = label;
      for (const l of meta.layers.filter((x) => x.kind === kind)) {
        const o = document.createElement("option");
        o.value = l.id;
        o.textContent = l.name;
        group.appendChild(o);
      }
      els.layer.appendChild(group);
    }
    els.layer.value = meta.default_layer;
    state.mode = meta.default_mode;
    for (const b of els.mode.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.mode === state.mode));
    const shapes = await getJSON(`/api/map/shapes?v=${meta.shapes_version}`);
    state.ids = shapes.ids;
    try {
      buildMap(shapes);
    } catch (e) {
      showMessage("This browser can't draw the map (it needs WebGL). Dumpy can still answer questions on the right.");
      return;
    }
    setLayer(meta.default_layer);
  }

  init().catch((e) => showMessage(`The map couldn't load: ${e.message}`));
})();
