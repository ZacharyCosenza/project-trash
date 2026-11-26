// Draws the visual specs built by src/chat/visuals.py as plain SVG: trend (lines), bars, dumbbell, pairs and map (district outlines from
// /api/shapes, fetched once, zoomed from the whole city to the place asked about).
// Charts are drawn at the card's real width and redrawn when it resizes, so text keeps its size on a phone.

const COLORS = {blue: "#0039a6", orange: "#ff6319", grey: "#9aa1ad", grid: "#e3e6ec", ink: "#1b1b1b", muted: "#5c6370", white: "#ffffff"};
const LINE_COLORS = [COLORS.blue, COLORS.orange, COLORS.grey];
const SVG_NS = "http://www.w3.org/2000/svg";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function svgEl(tag, attrs, parent) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  if (parent) parent.appendChild(el);
  return el;
}

function text(parent, x, y, content, attrs) {
  const t = svgEl("text", {x, y, "font-size": 12, fill: COLORS.ink, ...attrs}, parent);
  t.textContent = content;
  return t;
}

function tip(parent, content) {
  svgEl("title", {}, parent).textContent = content;
}

function cap(s) {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

function trunc(s, n) {
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

function shortPlace(name) {
  const m = name.match(/\(([^,)]+)/);
  return m ? m[1].trim() : name.replace(/ block$/, "");
}

function niceMax(v) {
  if (v <= 0) return 1;
  const step = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * step >= v) return m * step;
  return 10 * step;
}

function fmt(v) {
  if (v === null || v === undefined) return "";
  return Math.abs(v) >= 100 || Number.isInteger(v) ? Math.round(v).toLocaleString() : v.toFixed(Math.abs(v) < 1 ? 2 : 1);
}

function periodLabel(x, grain) {
  if (grain === "month" && /^\d{4}-\d{2}$/.test(x)) return `${MONTHS[+x.slice(5, 7) - 1]} '${x.slice(2, 4)}`;
  if ((grain === "day" || grain === "week") && /^\d{4}-\d{2}-\d{2}$/.test(x)) return `${MONTHS[+x.slice(5, 7) - 1]} ${+x.slice(8, 10)}`;
  return x;
}

function drawTrend(svg, spec, W) {
  const several = spec.lines.length > 1;
  const m = {top: 10, right: several ? 104 : 34, bottom: 26, left: 38};
  const H = 200;
  svg.setAttribute("height", H);
  const iw = W - m.left - m.right, ih = H - m.top - m.bottom;
  const values = spec.lines.flatMap((l) => l.values).filter((v) => v !== null);
  const top = niceMax(Math.max(...values));
  const n = spec.x.length;
  const x = (i) => m.left + (n === 1 ? iw / 2 : (i * iw) / (n - 1));
  const y = (v) => m.top + ih - (v / top) * ih;
  for (const g of [0, top / 2, top]) {
    svgEl("line", {x1: m.left, x2: m.left + iw, y1: y(g), y2: y(g), stroke: COLORS.grid}, svg);
    text(svg, m.left - 6, y(g) + 4, fmt(g), {"text-anchor": "end", fill: COLORS.muted, "font-size": 11});
  }
  const ticks = Math.min(n, Math.max(2, Math.floor(iw / 90)));
  for (let k = 0; k < ticks; k++) {
    const i = Math.round((k * (n - 1)) / (ticks - 1 || 1));
    const anchor = k === 0 ? "start" : k === ticks - 1 ? "end" : "middle";
    text(svg, x(i), H - 8, periodLabel(spec.x[i], spec.grain), {"text-anchor": anchor, fill: COLORS.muted, "font-size": 11});
  }
  const ends = [];
  spec.lines.forEach((line, li) => {
    const color = LINE_COLORS[li];
    let d = "", pen = false;
    line.values.forEach((v, i) => {
      if (v === null) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    svgEl("path", {d, fill: "none", stroke: color, "stroke-width": 2.5, "stroke-linejoin": "round", "stroke-linecap": "round"}, svg);
    line.values.forEach((v, i) => {
      if (v === null) return;
      const hit = svgEl("circle", {cx: x(i), cy: y(v), r: 7, fill: "transparent"}, svg);
      tip(hit, `${several ? line.name + ", " : ""}${periodLabel(spec.x[i], spec.grain)}: ${fmt(v)}`);
    });
    const last = line.values.map((v, i) => [v, i]).filter(([v]) => v !== null).pop();
    if (last) {
      svgEl("circle", {cx: x(last[1]), cy: y(last[0]), r: 3.5, fill: color}, svg);
      ends.push({y: y(last[0]), x: x(last[1]), color, label: several ? trunc(shortPlace(line.name), 16) : fmt(last[0])});
    }
  });
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 14);
  for (const e of ends) text(svg, e.x + 7, e.y + 4, e.label, {fill: e.color, "font-weight": 600});
}

function rowName(r) {
  return (r.rank ? `${r.rank}. ` : "") + cap(r.name);
}

function drawBars(svg, spec, W) {
  const rows = spec.rows;
  const anyHighlight = rows.some((r) => r.highlight);
  const rowH = 40, labelW = 86;
  const H = rows.length * rowH + 4;
  svg.setAttribute("height", H);
  const max = Math.max(...rows.map((r) => r.value)) || 1;
  const maxChars = Math.floor(W / 7);
  rows.forEach((r, i) => {
    const y0 = i * rowH;
    const color = anyHighlight ? (r.highlight ? COLORS.orange : COLORS.grey) : COLORS.blue;
    text(svg, 0, y0 + 13, trunc(rowName(r), maxChars), {"font-weight": r.highlight ? 600 : 400});
    const w = Math.max(2, ((W - labelW) * r.value) / max);
    const bar = svgEl("rect", {x: 0, y: y0 + 19, width: w, height: 14, rx: 3, fill: color}, svg);
    tip(bar, `${cap(r.name)}: ${r.label}`);
    text(svg, w + 6, y0 + 30, r.label, {fill: r.highlight || !anyHighlight ? COLORS.ink : COLORS.muted, "font-weight": r.highlight ? 600 : 400});
  });
}

function legend(svg, items, y, W) {
  // Lays the items out left to right at their measured width, wrapping to a new line when the next one would pass W; returns the
  // baseline of the last line.
  let x = 0;
  for (const it of items) {
    const g = svgEl("g", {}, svg);
    const mark = it.swatch ? svgEl("rect", {x: 0, y: -10, width: 12, height: 12, rx: 2, fill: it.swatch}, g) : svgEl("circle", {cx: 5, cy: -4, r: 4.5, ...it.dot}, g);
    const label = text(g, it.swatch ? 17 : 14, 0, it.label, {fill: COLORS.muted, "font-size": 11});
    const width = (it.swatch ? 17 : 14) + label.getComputedTextLength();
    if (x > 0 && x + width > W) {
      x = 0;
      y += 18;
    }
    g.setAttribute("transform", `translate(${x},${y})`);
    x += width + 16;
  }
  return y;
}

function drawDumbbell(svg, spec, W) {
  const rows = spec.rows;
  const rowH = 40, labelW = 118;
  const top = legend(svg, [{label: spec.before_name || "before", dot: {fill: COLORS.white, stroke: COLORS.grey, "stroke-width": 2}},
                           {label: spec.after_name || "now", dot: {fill: COLORS.blue}}], 12, W) + 10;
  svg.setAttribute("height", top + rows.length * rowH);
  const max = Math.max(...rows.flatMap((r) => [r.value, r.before])) || 1;
  const sx = (v) => 6 + ((W - labelW - 12) * v) / max;
  const maxChars = Math.floor(W / 7);
  rows.forEach((r, i) => {
    const y0 = top + i * rowH;
    const now = r.highlight ? COLORS.orange : COLORS.blue;
    text(svg, 0, y0 + 13, trunc(rowName(r), maxChars), {"font-weight": r.highlight ? 600 : 400});
    const cy = y0 + 26;
    svgEl("line", {x1: sx(r.before), x2: sx(r.value), y1: cy, y2: cy, stroke: COLORS.grid, "stroke-width": 4, "stroke-linecap": "round"}, svg);
    svgEl("circle", {cx: sx(r.before), cy, r: 5, fill: COLORS.white, stroke: COLORS.grey, "stroke-width": 2}, svg);
    tip(svgEl("circle", {cx: sx(r.value), cy, r: 5.5, fill: now}, svg), `${cap(r.name)}: ${r.label}`);
    text(svg, Math.max(sx(r.value), sx(r.before)) + 10, cy + 4, r.label, {"font-weight": r.highlight ? 600 : 400});
  });
}

function drawPairs(svg, spec, W) {
  const rows = spec.rows;
  const rowH = 44, labelW = 92;
  const top = legend(svg, [{label: spec.own, dot: {fill: COLORS.orange}},
                           {label: spec.compare_name, dot: {fill: COLORS.white, stroke: COLORS.grey, "stroke-width": 2}}], 12, W) + 10;
  svg.setAttribute("height", top + rows.length * rowH);
  const maxChars = Math.floor(W / 7);
  rows.forEach((r, i) => {
    const y0 = top + i * rowH;
    text(svg, 0, y0 + 13, trunc(cap(r.name), maxChars));
    const max = Math.max(r.value, r.compare) * 1.1 || 1;
    const sx = (v) => 6 + ((W - labelW - 12) * v) / max;
    const cy = y0 + 28;
    svgEl("line", {x1: sx(0), x2: sx(max), y1: cy, y2: cy, stroke: COLORS.grid, "stroke-width": 4, "stroke-linecap": "round"}, svg);
    tip(svgEl("circle", {cx: sx(r.compare), cy, r: 5.5, fill: COLORS.white, stroke: COLORS.grey, "stroke-width": 2}, svg), `${spec.compare_name}: ${r.compare_label}`);
    tip(svgEl("circle", {cx: sx(r.value), cy, r: 6, fill: COLORS.orange}, svg), `${spec.own}: ${r.label}`);
    const t = text(svg, W - labelW + 10, cy + 4, "", {"font-size": 12});
    const own = svgEl("tspan", {fill: COLORS.orange, "font-weight": 600}, t);
    own.textContent = r.label;
    const rest = svgEl("tspan", {fill: COLORS.muted}, t);
    rest.textContent = ` vs ${r.compare_label}`;
  });
}

const SHADES = ["#dbe4f3", "#a9bde3", "#5f86ca", "#0039a6"];
const LAND = "#e6e9ef", PLACE_FILL = "#ffd9c7";
const COS_LAT = Math.cos((40.7 * Math.PI) / 180);
let shapesPromise = null;

function loadShapes() {
  if (window.DUMPY_SHAPES) return Promise.resolve(window.DUMPY_SHAPES);
  if (!shapesPromise) {
    shapesPromise = fetch("/api/shapes").then((r) => {
      if (!r.ok) throw new Error("shapes");
      return r.json();
    }).catch((e) => { shapesPromise = null; throw e; });
  }
  return shapesPromise;
}

function project(lon, lat) {
  return [(lon + 74.3) * COS_LAT * 1000, (40.95 - lat) * 1000];
}

function outline(geometry, box) {
  const polys = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  let d = "";
  for (const poly of polys) for (const ring of poly) {
    ring.forEach(([lon, lat], i) => {
      const [x, y] = project(lon, lat);
      if (box) { box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y); }
      d += `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    });
    d += "Z";
  }
  return d;
}

function fitBox(box, aspect, pad, minW) {
  let [x0, y0, x1, y1] = box;
  let w = Math.max(x1 - x0, minW), h = Math.max(y1 - y0, minW / aspect);
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  w *= 1 + pad; h *= 1 + pad;
  if (w / h > aspect) h = w / aspect; else w = h * aspect;
  return [cx - w / 2, cy - h / 2, w, h];
}

function drawMap(svg, spec, W, shapes, animate) {
  const H = Math.round(Math.min(W * 0.8, 360));
  const map = svgEl("svg", {x: 0, y: 0, width: W, height: H, preserveAspectRatio: "xMidYMid meet", style: "overflow: hidden"}, svg);
  const shade = spec.shade || {};
  const shaded = Array.isArray(shade) ? new Set(shade) : null;
  const all = [Infinity, Infinity, -Infinity, -Infinity], target = [Infinity, Infinity, -Infinity, -Infinity];
  const focus = new Set(spec.focus);
  const paths = {};
  for (const f of shapes.features) {
    const id = f.properties.place_id;
    const d = outline(f.geometry, all);
    if (focus.has(id)) outline(f.geometry, target);
    paths[id] = d;
    let fill = LAND;
    if (shaded) { if (shaded.has(id)) fill = PLACE_FILL; } else if (id in shade) fill = SHADES[shade[id]];
    const el = svgEl("path", {d, fill, stroke: COLORS.white, "stroke-width": 1, "vector-effect": "non-scaling-stroke", "fill-rule": "evenodd"}, map);
    tip(el, f.properties.name + (spec.values && spec.values[id] ? `: ${spec.values[id]}` : ""));
  }
  const edge = spec.mode === "districts" ? COLORS.orange : spec.mode === "blocks" ? COLORS.blue : COLORS.orange;
  for (const id of spec.outline || []) {
    if (paths[id]) svgEl("path", {d: paths[id], fill: "none", stroke: edge, "stroke-width": 2.5, "vector-effect": "non-scaling-stroke", "pointer-events": "none"}, map);
  }
  const aspect = W / H;
  const city = fitBox(all, aspect, 0.04, 0);
  const goal = focus.size ? fitBox(target, aspect, 0.25, (all[2] - all[0]) * 0.08) : city;
  const setBox = (b) => map.setAttribute("viewBox", b.map((v) => v.toFixed(2)).join(" "));
  const dots = () => {
    const k = goal[2] / W;
    spec.points.forEach((p) => {
      const [x, y] = project(p.lon, p.lat);
      const g = svgEl("g", {}, map);
      const color = p.highlight ? COLORS.orange : COLORS.blue;
      svgEl("circle", {cx: x, cy: y, r: (p.n ? 9 : 6) * k, fill: color, stroke: COLORS.white, "stroke-width": 1.5, "vector-effect": "non-scaling-stroke"}, g);
      if (p.n) text(g, x, y + 3.6 * k, String(p.n), {"text-anchor": "middle", "font-size": 10.5 * k, fill: COLORS.white, "font-weight": 700});
      tip(g, p.name + (p.label ? `: ${p.label}` : ""));
    });
  };
  const still = !animate || !focus.size || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (still) {
    setBox(goal);
    dots();
  } else {
    setBox(city);
    const start = performance.now(), ms = 700;
    const step = (now) => {
      const u = Math.min(1, (now - start) / ms), e = u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
      setBox(city.map((c, i) => c + (goal[i] - c) * e));
      if (u < 1) requestAnimationFrame(step); else dots();
    };
    requestAnimationFrame(step);
  }
  let y = H + 24;
  if (spec.mode === "districts") {
    y = legend(svg, spec.legend.map((label, i) => ({label, swatch: SHADES[i]})), y, W) + 8;
  } else {
    const maxChars = Math.floor((W - 90) / 6.8);
    spec.points.forEach((p) => {
      const color = p.highlight ? COLORS.orange : COLORS.blue;
      svgEl("circle", {cx: 8, cy: y - 4, r: 8, fill: color}, svg);
      if (p.n) text(svg, 8, y, String(p.n), {"text-anchor": "middle", "font-size": 10, fill: COLORS.white, "font-weight": 700});
      text(svg, 24, y, trunc(p.name, maxChars), {"font-weight": p.highlight ? 600 : 400});
      if (p.label) text(svg, W, y, p.label, {"text-anchor": "end", "font-weight": p.highlight ? 600 : 400});
      y += 20;
    });
    y = spec.points.length ? y - 12 : H;
  }
  svg.setAttribute("height", y);
}

const DRAW = {trend: drawTrend, bars: drawBars, dumbbell: drawDumbbell, pairs: drawPairs, map: drawMap};

function renderVisual(spec) {
  const card = document.createElement("figure");
  card.className = "visual";
  const title = document.createElement("figcaption");
  const h = document.createElement("div");
  h.className = "visual-title";
  h.textContent = spec.title;
  const sub = document.createElement("div");
  sub.className = "visual-subtitle";
  sub.textContent = spec.subtitle;
  title.append(h, sub);
  const holder = document.createElement("div");
  holder.className = "visual-chart";
  card.append(title, holder);
  if (spec.note) {
    const note = document.createElement("div");
    note.className = "visual-note";
    note.textContent = spec.note;
    card.appendChild(note);
  }
  const source = document.createElement("div");
  source.className = "visual-source";
  source.textContent = spec.source;
  card.appendChild(source);
  let lastWidth = 0, drawn = false;
  const draw = () => {
    const W = Math.floor(holder.clientWidth);
    if (!W || W === lastWidth || !DRAW[spec.kind]) return;
    lastWidth = W;
    const animate = !drawn;
    drawn = true;
    const paint = (shapes) => {
      holder.innerHTML = "";
      const svg = svgEl("svg", {width: W, role: "img", "aria-label": `${spec.title}. ${spec.subtitle}`}, holder);
      DRAW[spec.kind](svg, spec, W, shapes, animate);
    };
    if (spec.kind === "map") loadShapes().then(paint).catch(() => { holder.textContent = "The map couldn't load. Try again in a moment."; });
    else paint(null);
  };
  new ResizeObserver(draw).observe(holder);
  return card;
}
