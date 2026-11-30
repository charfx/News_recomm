// interactions.js : page admin « Interactions »
// Lit GET /admin/interactions et dessine les graphiques à la main (HTML + SVG, sans librairie).
// Dépend de common.js (API, authFetch, escapeHtml, requireAdmin, fetchAdminData...).

// Couleurs (mêmes valeurs que style.css)
const COLOR_POS = [20, 48, 92];      // bleu nuit  #14305c  → score positif
const COLOR_NEG = [168, 50, 43];     // rouge brique #a8322b → score négatif
const COLOR_MID = [236, 231, 220];   // neutre #ece7dc      → 0 (aucune interaction)
const NEUTRAL = "rgb(236,231,220)";

// Libellés français des types d'événements
const EVENT_LABELS = {
  click: "Clic", like: "J'aime", share: "Partage", dislike: "Je n'aime pas", skip: "Ignoré",
  // vidéos
  play: "Lecture", pause: "Pause", ended: "Terminée", heartbeat: "Heartbeat",
  seek_forward: "Saut avant", seek_backward: "Retour arrière",
  progress_25: "Palier 25 %", progress_50: "Palier 50 %", progress_75: "Palier 75 %",
};

const FUNNEL_LABELS = {
  play: "Lancée", progress_25: "25 % atteint", progress_50: "50 % atteint",
  progress_75: "75 % atteint", ended: "Terminée", like: "Aimée", share: "Partagée",
};

const fmt = n => Number(n).toLocaleString("fr-FR");
const pct = (x, digits = 0) =>
  `${(x * 100).toLocaleString("fr-FR", { maximumFractionDigits: digits })} %`;

// ---------- 1. Infobulle partagée ----------
const tooltip = document.getElementById("tooltip");

function showTip(html, x, y) {
  tooltip.innerHTML = html;
  tooltip.classList.add("is-visible");
  // On place l'infobulle près de la souris sans sortir de l'écran
  const w = tooltip.offsetWidth, h = tooltip.offsetHeight;
  let left = x + 14, top = y + 14;
  if (left + w > window.innerWidth - 8) left = x - w - 14;
  if (top + h > window.innerHeight - 8) top = y - h - 14;
  tooltip.style.left = `${Math.max(8, left)}px`;
  tooltip.style.top = `${Math.max(8, top)}px`;
}

function hideTip() {
  tooltip.classList.remove("is-visible");
}

// Tout élément portant data-tip affiche son contenu au survol
document.addEventListener("mousemove", e => {
  const target = e.target.closest("[data-tip]");
  if (target) showTip(target.dataset.tip, e.clientX, e.clientY);
  else hideTip();
});

// ---------- 2. Chiffres clés ----------
// items = [[valeur affichée, libellé], ...]
function renderKpis(elementId, items) {
  document.getElementById(elementId).innerHTML = items.map(([value, label]) => `
    <div class="kpi">
      <div class="kpi-value">${escapeHtml(value)}</div>
      <div class="kpi-label">${escapeHtml(label)}</div>
    </div>`).join("");
}

// ---------- 3. Barres horizontales (gère les valeurs négatives) ----------
// rows = [{ label, value, tip }]
function renderHBars(elementId, rows) {
  const el = document.getElementById(elementId);
  if (!rows.length) { el.innerHTML = `<li class="empty">Aucune donnée.</li>`; return; }

  const maxPos = Math.max(0, ...rows.map(r => r.value));
  const maxNeg = Math.max(0, ...rows.map(r => -r.value));
  const span = (maxPos + maxNeg) || 1;
  const axis = (maxNeg / span) * 100;          // position du zéro, en %

  el.innerHTML = rows.map(r => {
    const width = (Math.abs(r.value) / span) * 100;
    const neg = r.value < 0;
    const left = neg ? axis - width : axis;
    return `
      <li class="hbar" data-tip="${escapeHtml(r.tip)}">
        <span class="hbar-label">${escapeHtml(r.label)}</span>
        <span class="hbar-track">
          <span class="hbar-fill${neg ? " is-neg" : ""}" style="left:${left}%;width:${width}%"></span>
          ${maxNeg > 0 ? `<span class="hbar-axis" style="left:${axis}%"></span>` : ""}
        </span>
        <span class="hbar-value">${fmt(r.value)}</span>
      </li>`;
  }).join("");
}

// ---------- 4. Barres verticales par jour (SVG) ----------
// Arrondit le maximum de l'axe à une valeur « ronde » (10, 20, 50, 100...)
function niceMax(value) {
  if (value <= 0) return 1;
  const pow = 10 ** Math.floor(Math.log10(value));
  const n = value / pow;
  const nice = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return nice * pow;
}

function renderByDay(elementId, days) {
  const el = document.getElementById(elementId);
  if (!days.length) { el.innerHTML = `<p class="empty">Aucune donnée.</p>`; return; }

  // Dimensions du dessin (le SVG s'adapte ensuite à la largeur grâce au viewBox)
  const W = 600, H = 240, m = { top: 12, right: 8, bottom: 28, left: 36 };
  const plotW = W - m.left - m.right, plotH = H - m.top - m.bottom;
  const max = niceMax(Math.max(...days.map(d => d.count)));
  const step = plotW / days.length;
  const barW = Math.max(2, step - 4);               // 4 px d'écart entre les barres
  const y = v => m.top + plotH - (v / max) * plotH;
  const labelEvery = Math.ceil(days.length / 8);    // pas plus de ~8 dates sous l'axe

  // Grille horizontale : 4 graduations
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(t => t * max);
  const grid = ticks.map(t => `
    <line x1="${m.left}" x2="${W - m.right}" y1="${y(t)}" y2="${y(t)}"></line>
    <text x="${m.left - 6}" y="${y(t) + 4}" text-anchor="end">${fmt(Math.round(t))}</text>`).join("");

  const bars = days.map((d, i) => {
    const x = m.left + i * step + (step - barW) / 2;
    const h = Math.max(0, m.top + plotH - y(d.count));
    const date = new Date(d.day + "T00:00:00");
    const short = date.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit" });
    const long = date.toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    const r = Math.min(4, barW / 2, h);             // bout arrondi de 4 px, base droite
    const top = m.top + plotH - h;
    const path = h > 0
      ? `M${x},${m.top + plotH} V${top + r} Q${x},${top} ${x + r},${top} H${x + barW - r} Q${x + barW},${top} ${x + barW},${top + r} V${m.top + plotH} Z`
      : "";
    const tip = `<strong>${escapeHtml(long)}</strong><br>${fmt(d.count)} événements`;
    return `
      <g class="day-col" data-tip="${escapeHtml(tip)}">
        <rect class="day-hit" x="${m.left + i * step}" y="${m.top}" width="${step}" height="${plotH}"></rect>
        ${path ? `<path class="day-bar" d="${path}"></path>` : ""}
        ${i % labelEvery === 0 ? `<text x="${x + barW / 2}" y="${H - 8}" text-anchor="middle">${short}</text>` : ""}
      </g>`;
  }).join("");

  el.innerHTML = `
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img"
         aria-label="Nombre d'événements par jour, du ${escapeHtml(days[0].day)} au ${escapeHtml(days[days.length - 1].day)}">
      <g class="grid">${grid}</g>
      <line class="baseline" x1="${m.left}" x2="${W - m.right}" y1="${m.top + plotH}" y2="${m.top + plotH}"></line>
      ${bars}
    </svg>`;
}

// ---------- 5. Top articles / top vidéos ----------
function renderTopItems(elementId, items, n, renderTitle) {
  const el = document.getElementById(elementId);
  if (!items.length) { el.innerHTML = `<li class="empty">Aucune donnée.</li>`; return; }
  el.innerHTML = items.slice(0, n).map(a => `
    <li>
      ${renderTitle(a)}
      <span class="top-score">${fmt(a.score)}</span>
    </li>`).join("");
}

const articleTitle = a => `
  <span class="top-title">
    <span class="cat">${escapeHtml(a.category)}</span>
    ${escapeHtml(a.title)}
  </span>`;

const videoTitle = v => {
  const thumb = v.thumbnail_url || `https://i.ytimg.com/vi/${encodeURIComponent(v.id)}/hqdefault.jpg`;
  const viewers = `${fmt(v.viewers)} spectateur${v.viewers > 1 ? "s" : ""}`;
  return `
    <span class="top-video">
      <img src="${escapeHtml(thumb)}" alt="" loading="lazy" width="96" height="54">
      <span class="top-title">
        <span class="cat">${escapeHtml(v.category || "")}</span>
        ${escapeHtml(v.title)}
        <span class="top-meta">${viewers} · complétion moyenne ${pct(v.completion)}</span>
      </span>
    </span>`;
};

// ---------- 6. Matrice user × item (heatmap) ----------
// Mélange deux couleurs RVB : t = 0 → a, t = 1 → b
function mix(a, b, t) {
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",")})`;
}

// Couleur divergente : négatif rouge, 0 neutre, positif bleu.
// Racine carrée pour que les petites valeurs restent visibles.
function cellColor(value, maxAbs) {
  if (!value) return NEUTRAL;
  const t = Math.sqrt(Math.min(1, Math.abs(value) / maxAbs));
  return mix(COLOR_MID, value > 0 ? COLOR_POS : COLOR_NEG, t);
}

function renderMatrix(elementId, legendId, matrix, noun = "article") {
  const el = document.getElementById(elementId);
  const users = matrix.users || [], items = matrix.items || [], values = matrix.values || [];
  if (!users.length || !items.length) { el.innerHTML = `<p class="empty">Aucune interaction.</p>`; return; }

  const maxAbs = Math.max(0, ...values.flat().map(v => Math.abs(v))) || 1;

  const head = items.map(it => `
    <th scope="col" title="${escapeHtml(it.title)}"><span>${escapeHtml(it.title)}</span></th>`).join("");

  const rows = users.map((u, r) => {
    const cells = items.map((it, c) => {
      const v = (values[r] && values[r][c]) || 0;
      const tip = `<strong>${escapeHtml(u.email)}</strong><br>${escapeHtml(it.title)}<br>Score : ${fmt(v)}`;
      return `<td style="background:${cellColor(v, maxAbs)}" data-tip="${escapeHtml(tip)}"
                  aria-label="${escapeHtml(`${u.email}, ${it.title} : ${v}`)}"></td>`;
    }).join("");
    return `<tr><th scope="row">${escapeHtml(u.email)}</th>${cells}</tr>`;
  }).join("");

  el.innerHTML = `
    <table class="matrix" aria-label="Score de chaque utilisateur pour chaque ${escapeHtml(noun)}">
      <thead><tr><td></td>${head}</tr></thead>
      <tbody>${rows}</tbody>
    </table>`;

  // Légende : rampe de couleurs de -max à +max
  document.getElementById(legendId).innerHTML = `
    <span>${fmt(-maxAbs)}</span>
    <span class="ramp" style="background:linear-gradient(90deg, ${mix(COLOR_MID, COLOR_NEG, 1)}, ${NEUTRAL} 50%, ${mix(COLOR_MID, COLOR_POS, 1)})"></span>
    <span>+${fmt(maxAbs)}</span>
    <span>· rouge = désintérêt, neutre = aucune interaction, bleu = intérêt</span>`;
}

// ---------- 7. Assemblage ----------
function byTypeRows(byType) {
  const total = byType.reduce((s, t) => s + t.count, 0) || 1;
  return byType.map(t => {
    const label = EVENT_LABELS[t.event_type] || t.event_type;
    return {
      label,
      value: t.count,
      tip: `<strong>${escapeHtml(label)}</strong><br>${fmt(t.count)} événements (${Math.round(t.count / total * 100)} %)`,
    };
  });
}

function renderNewsPanel(data) {
  const k = data.kpis || { users: 0, items: 0, events: 0, density: 0 };
  renderKpis("kpis", [
    [fmt(k.users), "Utilisateurs"],
    [fmt(k.items), "Articles"],
    [fmt(k.events), "Événements"],
    [pct(k.density, 2), "Densité de la matrice"],
  ]);
  renderHBars("by-type", byTypeRows(data.by_type || []));
  renderByDay("by-day", data.by_day || []);
  renderTopItems("top-items", data.top_items || [], 10, articleTitle);
  renderHBars("top-categories", (data.top_categories || []).map(c => ({
    label: c.category,
    value: c.score,
    tip: `<strong>${escapeHtml(c.category)}</strong><br>Score cumulé : ${fmt(c.score)}`,
  })));
  renderMatrix("matrix", "matrix-legend", data.matrix || {}, "article");
  document.getElementById("tab-news-count").textContent = fmt(k.events);
}

function renderVideoPanel(v) {
  const k = v.kpis || { users: 0, items: 0, events: 0, density: 0, watch_minutes: 0 };
  renderKpis("v-kpis", [
    [fmt(k.users), "Spectateurs"],
    [fmt(k.items), "Vidéos vues"],
    [fmt(k.events), "Événements"],
    [`${fmt(k.watch_minutes || 0)} min`, "Temps de visionnage"],
    [pct(k.density, 2), "Densité de la matrice"],
  ]);
  renderHBars("v-by-type", byTypeRows(v.by_type || []));
  renderByDay("v-by-day", v.by_day || []);
  renderTopItems("v-top-items", v.top_items || [], 5, videoTitle);

  // Entonnoir : chaque étape rapportée au nombre de lectures lancées
  const funnel = v.funnel || [];
  const started = (funnel.find(s => s.step === "play") || {}).count || 0;
  renderHBars("v-funnel", funnel.map(s => {
    const label = FUNNEL_LABELS[s.step] || s.step;
    const share = started ? ` — ${pct(s.count / started)} des lectures` : "";
    return { label, value: s.count, tip: `<strong>${escapeHtml(label)}</strong><br>${fmt(s.count)} couples spectateur × vidéo${share}` };
  }));

  renderMatrix("v-matrix", "v-matrix-legend", v.matrix || {}, "vidéo");
  document.getElementById("tab-videos-count").textContent = fmt(k.events);
}

function renderDashboard(data) {
  renderNewsPanel(data);
  renderVideoPanel(data.videos || {});
  document.getElementById("dashboard").setAttribute("aria-busy", "false");
}

// ---------- 7 bis. Onglets Articles / Vidéos ----------
const TABS = ["news", "videos"];

function selectTab(name, focus = false) {
  TABS.forEach(t => {
    const tab = document.getElementById(`tab-${t}`);
    const on = t === name;
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
    document.getElementById(`panel-${t}`).hidden = !on;
    if (on && focus) tab.focus();
  });
  try { sessionStorage.setItem("interactionsTab", name); } catch { /* stockage indisponible */ }
  history.replaceState(null, "", name === "videos" ? "#videos" : location.pathname);
}

TABS.forEach((t, i) => {
  const tab = document.getElementById(`tab-${t}`);
  tab.addEventListener("click", () => selectTab(t));
  tab.addEventListener("keydown", e => {             // flèches gauche / droite entre les onglets
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const next = TABS[(i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length];
    selectTab(next, true);
  });
});

(() => {
  let initial = location.hash === "#videos" ? "videos" : null;
  if (!initial) {
    try { initial = sessionStorage.getItem("interactionsTab"); } catch { /* stockage indisponible */ }
  }
  selectTab(TABS.includes(initial) ? initial : "news");
})();

function showLoadError(text) {
  document.getElementById("dashboard").hidden = true;
  const err = document.getElementById("load-error");
  err.textContent = text;
  err.hidden = false;
}

document.getElementById("logout").addEventListener("click", logout);

// ---------- 8. Démarrage ----------
requireAdmin()
  .then(async me => {
    renderHeader(me);
    try {
      const { data } = await fetchAdminData("/admin/interactions", "mock-interactions.json?v=1");
      renderDashboard(data);
    } catch {
      showLoadError("Impossible de charger les interactions. Vérifiez que l'API est démarrée, puis rechargez la page.");
    }
  })
  .catch(() => showLoadError("Le service est momentanément indisponible."));
