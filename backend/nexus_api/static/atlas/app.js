const TYPE_META = {
  all: { label: "Tudo", color: "#e2e8f0" },
  idea: { label: "Ideias", color: "#2dd4bf" },
  task: { label: "Tarefas", color: "#f59e0b" },
  event: { label: "Eventos", color: "#a78bfa" },
  note: { label: "Notas", color: "#38bdf8" },
  decision: { label: "Decisoes", color: "#fb7185" },
  document: { label: "Documentos", color: "#818cf8" },
  concept: { label: "Assuntos", color: "#eab308" },
  person: { label: "Pessoas", color: "#f472b6" },
  project: { label: "Projetos", color: "#22c55e" },
  message: { label: "Mensagens", color: "#94a3b8" },
  contact_note: { label: "Pessoas", color: "#f472b6" },
  project_update: { label: "Projetos", color: "#22c55e" },
  question: { label: "Perguntas", color: "#60a5fa" },
  unknown: { label: "Outros", color: "#cbd5e1" },
};

const canvas = document.getElementById("memory-canvas");
const ctx = canvas.getContext("2d");
const inspector = document.getElementById("inspector");
const controlPanel = document.getElementById("control-panel");
const panelToggle = document.getElementById("panel-toggle");
const filtersEl = document.getElementById("type-filters");
const searchInput = document.getElementById("search-input");
const livePill = document.getElementById("live-pill");

const state = {
  graph: { nodes: [], edges: [], memories: [], counts: { nodes: 0, edges: 0, memories: 0 } },
  nodes: [],
  edges: [],
  selectedId: null,
  activeType: "all",
  query: "",
  width: 0,
  height: 0,
  dpr: 1,
  rotationX: -0.25,
  rotationY: 0.42,
  zoom: 1,
  panX: 0,
  panY: 0,
  dragging: false,
  lastPointer: null,
  pointerMoved: false,
  reduceMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
};

function hashString(value) {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function randomFrom(seed) {
  let t = seed + 0x6d2b79f5;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}

function typeAngle(type) {
  const keys = ["idea", "task", "event", "note", "decision", "document", "concept", "person", "project", "question"];
  const index = Math.max(0, keys.indexOf(type));
  return (index / keys.length) * Math.PI * 2;
}

function layoutNode(node, index, total) {
  const seed = hashString(node.id);
  const layer = typeAngle(node.type);
  const spread = 180 + randomFrom(seed) * 420;
  const orbit = layer + (randomFrom(seed + 7) - 0.5) * 0.86 + index * 0.024;
  const depth = (randomFrom(seed + 13) - 0.5) * 620;
  const yWave = Math.sin(index * 1.618 + layer) * 180 + (randomFrom(seed + 29) - 0.5) * 240;
  const crowdedScale = total > 140 ? 1.35 : total > 60 ? 1.15 : 1;

  return {
    ...node,
    x: Math.cos(orbit) * spread * crowdedScale,
    y: yWave * crowdedScale,
    z: Math.sin(orbit) * spread * crowdedScale + depth,
    baseSize: node.shape === "star" ? 30 : node.id.startsWith("memory:") ? 13 : node.type === "project" ? 18 : 12,
    screenX: 0,
    screenY: 0,
    screenSize: 0,
    depthScale: 1,
    visible: true,
    color: node.color || TYPE_META[node.type]?.color || TYPE_META.unknown.color,
  };
}

function rebuildScene() {
  const total = state.graph.nodes.length || 1;
  state.nodes = state.graph.nodes.map((node, index) => layoutNode(node, index, total));
  const known = new Set(state.nodes.map((node) => node.id));
  state.edges = state.graph.edges.filter((edge) => known.has(edge.source) && known.has(edge.target));
  renderFilters();
  updateCounts();
}

function renderFilters() {
  const presentTypes = Array.from(new Set(state.nodes.map((node) => node.type))).sort();
  const types = ["all", ...presentTypes];
  filtersEl.innerHTML = "";
  for (const type of types) {
    const meta = TYPE_META[type] || TYPE_META.unknown;
    const button = document.createElement("button");
    button.className = `type-chip${state.activeType === type ? " active" : ""}`;
    button.type = "button";
    button.textContent = meta.label;
    button.style.setProperty("--chip-color", meta.color);
    button.addEventListener("click", () => {
      state.activeType = type;
      renderFilters();
    });
    filtersEl.appendChild(button);
  }
}

function updateCounts() {
  document.getElementById("node-count").textContent = String(state.graph.counts.nodes ?? state.nodes.length);
  document.getElementById("edge-count").textContent = String(state.graph.counts.edges ?? state.edges.length);
  document.getElementById("memory-count").textContent = String(state.graph.counts.memories ?? state.graph.memories.length);
  document.getElementById("updated-at").textContent = new Date().toLocaleTimeString("pt-BR", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function setLive(ok) {
  livePill.classList.toggle("offline", !ok);
  livePill.querySelector("strong").textContent = ok ? "Ao vivo" : "Offline";
}

async function loadGraph() {
  try {
    const response = await fetch("/atlas/graph", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.graph = await response.json();
    rebuildScene();
    setLive(true);
  } catch (error) {
    setLive(false);
  }
}

function resize() {
  state.dpr = Math.min(window.devicePixelRatio || 1, 2);
  state.width = window.innerWidth;
  state.height = window.innerHeight;
  canvas.width = Math.floor(state.width * state.dpr);
  canvas.height = Math.floor(state.height * state.dpr);
  canvas.style.width = `${state.width}px`;
  canvas.style.height = `${state.height}px`;
  ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
}

function rotatePoint(node) {
  const cosY = Math.cos(state.rotationY);
  const sinY = Math.sin(state.rotationY);
  const cosX = Math.cos(state.rotationX);
  const sinX = Math.sin(state.rotationX);

  const x1 = node.x * cosY - node.z * sinY;
  const z1 = node.x * sinY + node.z * cosY;
  const y1 = node.y * cosX - z1 * sinX;
  const z2 = node.y * sinX + z1 * cosX;
  const perspective = 920;
  const depthScale = perspective / (perspective + z2);
  return {
    x: state.width / 2 + state.panX + x1 * depthScale * state.zoom,
    y: state.height / 2 + state.panY + y1 * depthScale * state.zoom,
    z: z2,
    scale: depthScale,
  };
}

function nodeMatches(node) {
  if (state.activeType !== "all" && node.type !== state.activeType) return false;
  if (!state.query) return true;
  const haystack = `${node.label} ${node.type} ${node.key} ${JSON.stringify(node.properties || {})}`.toLowerCase();
  return haystack.includes(state.query);
}

function projectNodes() {
  for (const node of state.nodes) {
    const projected = rotatePoint(node);
    node.screenX = projected.x;
    node.screenY = projected.y;
    node.depthScale = projected.scale;
    node.screenSize = Math.max(6, node.baseSize * projected.scale * state.zoom);
    node.visible =
      nodeMatches(node) &&
      projected.scale > 0.38 &&
      projected.x > -80 &&
      projected.x < state.width + 80 &&
      projected.y > -80 &&
      projected.y < state.height + 80;
  }
}

function drawBackground(time) {
  ctx.clearRect(0, 0, state.width, state.height);
  ctx.save();
  ctx.globalAlpha = 0.45;
  const gridSize = 64 * state.zoom;
  const offsetX = (state.panX * 0.18 + time * 0.006) % gridSize;
  const offsetY = (state.panY * 0.18) % gridSize;
  ctx.strokeStyle = "rgba(148, 163, 184, 0.06)";
  ctx.lineWidth = 1;
  for (let x = offsetX; x < state.width; x += gridSize) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, state.height);
    ctx.stroke();
  }
  for (let y = offsetY; y < state.height; y += gridSize) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(state.width, y);
    ctx.stroke();
  }
  ctx.restore();
}

function drawEdges(time) {
  const nodeById = new Map(state.nodes.map((node) => [node.id, node]));
  ctx.save();
  ctx.lineCap = "round";
  for (const edge of state.edges) {
    const source = nodeById.get(edge.source);
    const target = nodeById.get(edge.target);
    if (!source?.visible || !target?.visible) continue;
    const selected = state.selectedId === source.id || state.selectedId === target.id;
    const alpha = selected ? 0.88 : 0.2 + Math.min(0.22, edge.strength * 0.18);
    const pulse = state.reduceMotion ? 0 : Math.sin(time * 0.002 + hashString(edge.id) * 0.001) * 0.16;
    const gradient = ctx.createLinearGradient(source.screenX, source.screenY, target.screenX, target.screenY);
    gradient.addColorStop(0, withAlpha(source.color, alpha + pulse));
    gradient.addColorStop(1, withAlpha(target.color, alpha + pulse));
    ctx.strokeStyle = gradient;
    ctx.lineWidth = selected ? 2.2 : 1.1;
    ctx.beginPath();
    ctx.moveTo(source.screenX, source.screenY);
    const midX = (source.screenX + target.screenX) / 2;
    const midY = (source.screenY + target.screenY) / 2 - 18 * state.zoom;
    ctx.quadraticCurveTo(midX, midY, target.screenX, target.screenY);
    ctx.stroke();
  }
  ctx.restore();
}

function drawNodes(time) {
  const ordered = [...state.nodes].sort((a, b) => a.depthScale - b.depthScale);
  for (const node of ordered) {
    if (!node.visible) continue;
    const selected = state.selectedId === node.id;
    const seed = hashString(node.id);
    const pulse = state.reduceMotion ? 0 : Math.sin(time * 0.003 + seed * 0.01) * 0.22;
    const radius = node.screenSize * (selected ? 1.42 : 1 + pulse * 0.1);

    ctx.save();
    ctx.translate(node.screenX, node.screenY);
    ctx.globalAlpha = Math.min(1, Math.max(0.26, node.depthScale));

    const glow = ctx.createRadialGradient(0, 0, radius * 0.2, 0, 0, radius * 2.9);
    glow.addColorStop(0, withAlpha(node.color, selected ? 0.82 : 0.44));
    glow.addColorStop(1, withAlpha(node.color, 0));
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(0, 0, radius * 2.8, 0, Math.PI * 2);
    ctx.fill();

    drawShape(node.shape, radius, node.color, selected);

    if (selected || radius > 13 || state.query) {
      drawLabel(node, radius);
    }
    ctx.restore();
  }
}

function drawShape(shape, radius, color, selected) {
  ctx.shadowColor = color;
  ctx.shadowBlur = selected ? 26 : 14;
  ctx.lineWidth = selected ? 2.2 : 1.4;
  ctx.strokeStyle = "rgba(255, 255, 255, 0.68)";
  const fill = ctx.createLinearGradient(-radius, -radius, radius, radius);
  fill.addColorStop(0, withAlpha("#ffffff", 0.56));
  fill.addColorStop(0.2, withAlpha(color, 0.95));
  fill.addColorStop(1, withAlpha("#020617", 0.36));
  ctx.fillStyle = fill;

  if (shape === "star") return star(radius);
  if (shape === "triangle") return polygon(3, radius, -Math.PI / 2);
  if (shape === "cube") return roundedRect(-radius, -radius, radius * 2, radius * 2, Math.max(3, radius * 0.2));
  if (shape === "hexagon") return polygon(6, radius, Math.PI / 6);
  if (shape === "octagon") return polygon(8, radius, Math.PI / 8);
  if (shape === "diamond") return polygon(4, radius, Math.PI / 4);

  ctx.beginPath();
  ctx.arc(0, 0, radius, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
}

function star(radius, points = 5) {
  // Estrela de 5 pontas — exclusiva do nó central (Rafael).
  const inner = radius * 0.46;
  ctx.beginPath();
  for (let index = 0; index < points * 2; index += 1) {
    const r = index % 2 === 0 ? radius : inner;
    const angle = -Math.PI / 2 + (index / (points * 2)) * Math.PI * 2;
    const x = Math.cos(angle) * r;
    const y = Math.sin(angle) * r;
    if (index === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  ctx.fill();
  ctx.stroke();
}

function polygon(points, radius, rotation) {
  ctx.beginPath();
  for (let index = 0; index < points; index += 1) {
    const angle = rotation + (index / points) * Math.PI * 2;
    const x = Math.cos(angle) * radius;
    const y = Math.sin(angle) * radius;
    if (index === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  ctx.fill();
  ctx.stroke();
}

function roundedRect(x, y, width, height, radius) {
  ctx.beginPath();
  ctx.roundRect(x, y, width, height, radius);
  ctx.fill();
  ctx.stroke();
}

function drawLabel(node, radius) {
  const text = node.label.length > 34 ? `${node.label.slice(0, 33)}...` : node.label;
  ctx.shadowBlur = 18;
  ctx.font = "600 12px Inter, system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const width = Math.min(240, ctx.measureText(text).width + 18);
  const x = -width / 2;
  const y = radius + 10;
  ctx.fillStyle = "rgba(2, 6, 23, 0.72)";
  ctx.strokeStyle = "rgba(226, 232, 240, 0.14)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.roundRect(x, y, width, 25, 7);
  ctx.fill();
  ctx.stroke();
  ctx.fillStyle = "#f8fafc";
  ctx.fillText(text, 0, y + 6, width - 12);
}

function withAlpha(hex, alpha) {
  const clean = hex.replace("#", "");
  const value = parseInt(clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean, 16);
  const r = (value >> 16) & 255;
  const g = (value >> 8) & 255;
  const b = value & 255;
  return `rgba(${r}, ${g}, ${b}, ${Math.max(0, Math.min(1, alpha))})`;
}

function render(time = 0) {
  if (!state.reduceMotion && !state.dragging) {
    state.rotationY += 0.00055;
  }
  projectNodes();
  drawBackground(time);
  drawEdges(time);
  drawNodes(time);
  if (state.nodes.length === 0) drawEmptyState();
  requestAnimationFrame(render);
}

function drawEmptyState() {
  ctx.save();
  ctx.textAlign = "center";
  ctx.fillStyle = "rgba(248, 250, 252, 0.92)";
  ctx.font = "700 24px Inter, system-ui, sans-serif";
  ctx.fillText("Atlas pronto para receber memorias", state.width / 2, state.height / 2 - 10);
  ctx.fillStyle = "rgba(148, 163, 184, 0.88)";
  ctx.font = "500 14px Inter, system-ui, sans-serif";
  ctx.fillText("As proximas capturas do Telegram aparecem aqui ao vivo.", state.width / 2, state.height / 2 + 22);
  ctx.restore();
}

function pickNode(x, y) {
  let best = null;
  let bestDistance = Infinity;
  for (const node of state.nodes) {
    if (!node.visible) continue;
    const distance = Math.hypot(node.screenX - x, node.screenY - y);
    if (distance < Math.max(18, node.screenSize * 1.9) && distance < bestDistance) {
      best = node;
      bestDistance = distance;
    }
  }
  return best;
}

function selectNode(node) {
  state.selectedId = node?.id || null;
  if (!node) return renderInspector(null);
  renderInspector(node);
}

function renderInspector(node) {
  if (!node) {
    inspector.innerHTML = `
      <div class="inspector-empty">
        <p class="eyebrow">Selecao</p>
        <h2>Toque em uma memoria</h2>
      </div>`;
    return;
  }
  const memory = state.graph.memories.find((item) => item.id === node.id);
  const meta = TYPE_META[node.type] || TYPE_META.unknown;
  const connected = state.edges
    .filter((edge) => edge.source === node.id || edge.target === node.id)
    .slice(0, 12)
    .map((edge) => {
      const otherId = edge.source === node.id ? edge.target : edge.source;
      const other = state.nodes.find((candidate) => candidate.id === otherId);
      return `${edge.relation}: ${other?.label || otherId}`;
    });
  const summary = memory?.summary || node.properties?.summary || node.label;
  const text = memory?.text || node.properties?.summary || "";
  const createdAt = memory?.created_at || node.created_at;
  const tags = memory?.metadata?.tags || [];

  inspector.innerHTML = `
    <p class="eyebrow">${escapeHtml(meta.label)}</p>
    <h2>${escapeHtml(node.label)}</h2>
    <div class="detail-meta">
      <span class="detail-pill">${escapeHtml(node.type)}</span>
      <span class="detail-pill">${escapeHtml(node.shape || "sphere")}</span>
      <span class="detail-pill">${formatDate(createdAt)}</span>
    </div>
    <p class="detail-text">${escapeHtml(summary)}</p>
    ${text ? detailSection("Origem", [text]) : ""}
    ${tags.length ? detailSection("Tags", tags.map((tag) => `#${tag}`)) : ""}
    ${connected.length ? detailSection("Conexoes", connected) : ""}
  `;
}

function detailSection(title, items) {
  return `
    <section class="detail-section">
      <h3>${escapeHtml(title)}</h3>
      <ul class="detail-list">
        ${items.map((item) => `<li>${escapeHtml(String(item))}</li>`).join("")}
      </ul>
    </section>`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function formatDate(value) {
  if (!value) return "--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "--";
  return date.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

canvas.addEventListener("pointerdown", (event) => {
  state.dragging = true;
  state.pointerMoved = false;
  state.lastPointer = { x: event.clientX, y: event.clientY };
  canvas.setPointerCapture(event.pointerId);
});

canvas.addEventListener("pointermove", (event) => {
  if (!state.dragging || !state.lastPointer) return;
  const dx = event.clientX - state.lastPointer.x;
  const dy = event.clientY - state.lastPointer.y;
  state.pointerMoved ||= Math.abs(dx) + Math.abs(dy) > 5;
  if (event.shiftKey) {
    state.panX += dx;
    state.panY += dy;
  } else {
    state.rotationY += dx * 0.006;
    state.rotationX = Math.max(-1.2, Math.min(1.2, state.rotationX + dy * 0.004));
  }
  state.lastPointer = { x: event.clientX, y: event.clientY };
});

canvas.addEventListener("pointerup", (event) => {
  state.dragging = false;
  state.lastPointer = null;
  if (!state.pointerMoved) {
    selectNode(pickNode(event.clientX, event.clientY));
  }
});

canvas.addEventListener(
  "wheel",
  (event) => {
    event.preventDefault();
    const direction = event.deltaY > 0 ? -1 : 1;
    state.zoom = Math.max(0.36, Math.min(2.8, state.zoom + direction * 0.1));
  },
  { passive: false },
);

searchInput.addEventListener("input", () => {
  state.query = searchInput.value.trim().toLowerCase();
});

document.getElementById("zoom-in").addEventListener("click", () => {
  state.zoom = Math.min(2.8, state.zoom + 0.16);
});

document.getElementById("zoom-out").addEventListener("click", () => {
  state.zoom = Math.max(0.36, state.zoom - 0.16);
});

document.getElementById("zoom-reset").addEventListener("click", () => {
  state.zoom = 1;
  state.panX = 0;
  state.panY = 0;
  state.rotationX = -0.25;
  state.rotationY = 0.42;
  selectNode(null);
});

window.addEventListener("resize", resize);

function setControlPanelCollapsed(collapsed) {
  controlPanel.classList.toggle("is-collapsed", collapsed);
  panelToggle.setAttribute("aria-expanded", String(!collapsed));
  panelToggle.setAttribute("aria-label", collapsed ? "Mostrar controles" : "Ocultar controles");
  panelToggle.setAttribute("title", collapsed ? "Mostrar controles" : "Ocultar controles");
  localStorage.setItem("nexus-atlas-controls-collapsed", collapsed ? "1" : "0");
}

panelToggle.addEventListener("click", () => {
  setControlPanelCollapsed(!controlPanel.classList.contains("is-collapsed"));
});

const modeToggles = Array.from(document.querySelectorAll(".mode-toggle"));
if (modeToggles.length) {
  const paint = (settings) => {
    for (const btn of modeToggles) {
      const on = !!settings[btn.dataset.key];
      btn.classList.toggle("is-on", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    }
  };
  fetch("/atlas/settings").then((r) => r.json()).then(paint).catch(() => {});
  for (const btn of modeToggles) {
    btn.addEventListener("click", () => {
      const next = !btn.classList.contains("is-on");
      fetch("/atlas/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ [btn.dataset.key]: next }),
      })
        .then((r) => r.json())
        .then(paint)
        .catch(() => {});
    });
  }
}

resize();
setControlPanelCollapsed(localStorage.getItem("nexus-atlas-controls-collapsed") === "1");
loadGraph();
setInterval(loadGraph, 5000);
requestAnimationFrame(render);
