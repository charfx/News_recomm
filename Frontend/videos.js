// videos.js : section « Vidéos » de la page d'accueil + suivi de lecture.
// À charger APRÈS common.js et app.js (utilise API, authFetch, escapeHtml, showToast).

(() => {
  const SEEK_TOLERANCE_S = 2;      // écart toléré avant de parler de « saut »
  const HEARTBEAT_MS = 10000;      // un heartbeat toutes les 10 s de lecture
  const TICK_MS = 1000;            // vérification des seeks / paliers chaque seconde
  const MILESTONES = [25, 50, 75];

  const section = document.getElementById("videos-section");
  const grid = document.getElementById("videos-grid");
  const dialog = document.getElementById("video-modal");
  const titleEl = document.getElementById("video-modal-title");
  const metaEl = document.getElementById("video-modal-meta");
  const playerHost = document.getElementById("video-player-host");
  const likeBtn = document.getElementById("video-like");
  const shareBtn = document.getElementById("video-share");
  const closeBtn = document.getElementById("video-close");

  if (!section || !dialog) return;

  const videosById = new Map();
  const likedVideos = new Set(JSON.parse(sessionStorage.getItem("likedVideos") || "[]"));

  // État de la lecture en cours (remis à zéro à chaque ouverture)
  let player = null;
  let current = null;              // la vidéo affichée
  let isPlaying = false;
  let heartbeatTimer = null;
  let tickTimer = null;
  let lastPos = 0;
  let lastTickAt = 0;
  let milestonesSent = new Set();
  let interacted = false;          // au moins un événement envoyé depuis la dernière ouverture

  // ---------- 1. Petits outils ----------
  function formatDuration(totalSeconds) {
    const s = Math.max(0, Math.round(Number(totalSeconds) || 0));
    return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }

  function round1(x) {
    return Math.round(x * 10) / 10;
  }

  function currentTime() {
    try { return Number(player && player.getCurrentTime()) || 0; } catch { return 0; }
  }

  // Envoi d'un événement : jamais bloquant, jamais d'alerte
  function sendEvent(event_type, extra = {}) {
    if (!current) return;
    interacted = true;
    const body = {
      video_id: current.id,
      event_type,
      position_s: round1(extra.position_s ?? currentTime()),
      from_s: extra.from_s ?? null,
      to_s: extra.to_s ?? null,
      watch_seconds: extra.watch_seconds ?? null,
    };
    try {
      authFetch(`${API}/video-events`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        keepalive: true,             // l'envoi survit à une fermeture d'onglet
      })
        .then(res => { if (!res.ok) console.warn("video-events", event_type, res.status); })
        .catch(err => console.warn("video-events", event_type, err));
    } catch (err) {
      console.warn("video-events", event_type, err);
    }
  }

  // ---------- 2. Chargement de l'API IFrame YouTube (une seule fois) ----------
  let ytReady = null;
  function loadYouTubeApi() {
    if (ytReady) return ytReady;
    ytReady = new Promise((resolve, reject) => {
      if (window.YT && window.YT.Player) return resolve(window.YT);
      const previous = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = () => {
        if (typeof previous === "function") previous();
        resolve(window.YT);
      };
      const script = document.createElement("script");
      script.src = "https://www.youtube.com/iframe_api";
      script.async = true;
      script.onerror = () => { ytReady = null; reject(new Error("iframe_api")); };
      document.head.appendChild(script);
    });
    return ytReady;
  }

  // ---------- 3. Affichage des cartes ----------
  function renderVideoCard(v) {
    const thumb = v.thumbnail_url || `https://i.ytimg.com/vi/${encodeURIComponent(v.id)}/hqdefault.jpg`;
    return `
      <li>
        <button class="video-card" type="button" data-video-id="${escapeHtml(v.id)}">
          <span class="video-thumb">
            <img src="${escapeHtml(thumb)}" alt="" loading="lazy" width="480" height="360">
            <span class="video-play" aria-hidden="true"></span>
            <span class="video-duration">${formatDuration(v.duration_s)}</span>
          </span>
          <span class="cat">${escapeHtml(v.category || "")}</span>
          <span class="video-title">${escapeHtml(v.title)}</span>
        </button>
      </li>`;
  }

  async function loadVideos() {
    try {
      const res = await authFetch(`${API}/recommendations/videos?k=3`);
      if (!res.ok) throw new Error(res.status);
      const data = await res.json();                                // {algorithm, strategy, items}
      const videos = Array.isArray(data.items) ? data.items : [];
      if (videos.length === 0) { section.hidden = true; return; }   // rien à montrer : section masquée
      section.dataset.strategy = data.strategy || "";
      videos.forEach(v => videosById.set(String(v.id), v));
      grid.innerHTML = videos.map(renderVideoCard).join("");
      section.hidden = false;
      loadYouTubeApi().catch(err => console.warn("YouTube iframe_api", err)); // préchargement
    } catch (err) {
      section.hidden = true;
      console.warn("videos", err);
    }
  }

  // ---------- 4. Timers ----------
  function startHeartbeat() {
    if (heartbeatTimer) return;
    heartbeatTimer = setInterval(() => {
      sendEvent("heartbeat", { watch_seconds: HEARTBEAT_MS / 1000 });
    }, HEARTBEAT_MS);
  }

  function stopHeartbeat() {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }

  function startTick() {
    if (tickTimer) return;
    lastPos = currentTime();
    lastTickAt = performance.now();
    tickTimer = setInterval(tick, TICK_MS);
  }

  function stopTick() {
    clearInterval(tickTimer);
    tickTimer = null;
  }

  // Chaque seconde : détecte un saut (seek) et les paliers de progression
  function tick() {
    if (!player || !current) return;
    const now = performance.now();
    const pos = currentTime();
    const elapsed = (now - lastTickAt) / 1000;
    let rate = 1;
    try { rate = Number(player.getPlaybackRate()) || 1; } catch { /* valeur par défaut */ }
    const expected = lastPos + (isPlaying ? elapsed * rate : 0);
    const drift = pos - expected;

    if (Math.abs(drift) > SEEK_TOLERANCE_S) {
      sendEvent(drift > 0 ? "seek_forward" : "seek_backward", {
        position_s: pos,
        from_s: round1(lastPos),
        to_s: round1(pos),
      });
    }

    checkMilestones(pos);
    lastPos = pos;
    lastTickAt = now;
  }

  function checkMilestones(pos) {
    let duration = 0;
    try { duration = Number(player.getDuration()) || 0; } catch { /* pas encore connue */ }
    if (!duration && current) duration = Number(current.duration_s) || 0;
    if (!duration) return;
    const pct = (pos / duration) * 100;
    for (const m of MILESTONES) {
      if (pct >= m && !milestonesSent.has(m)) {
        milestonesSent.add(m);
        sendEvent(`progress_${m}`, { position_s: pos });
      }
    }
  }

  // ---------- 5. Événements du lecteur ----------
  function onStateChange(e) {
    const S = window.YT.PlayerState;
    if (e.data === S.PLAYING) {
      if (!isPlaying) sendEvent("play");
      isPlaying = true;
      lastPos = currentTime();          // repart de la position réelle (évite un faux seek)
      lastTickAt = performance.now();
      startHeartbeat();
    } else if (e.data === S.PAUSED) {
      if (isPlaying) sendEvent("pause");
      isPlaying = false;
      stopHeartbeat();
    } else if (e.data === S.ENDED) {
      checkMilestones(currentTime());
      sendEvent("ended");
      isPlaying = false;
      stopHeartbeat();
    }
    // BUFFERING : on ne change rien, le contrôle de saut s'en charge
  }

  // ---------- 6. Modale ----------
  function updateLikeButton() {
    const liked = current && likedVideos.has(current.id);
    likeBtn.classList.toggle("is-active", Boolean(liked));
    likeBtn.setAttribute("aria-pressed", String(Boolean(liked)));
    likeBtn.textContent = liked ? "Aimé" : "J'aime";
  }

  async function openVideo(id) {
    const v = videosById.get(String(id));
    if (!v) return;
    current = v;
    isPlaying = false;
    milestonesSent = new Set();
    lastPos = 0;

    titleEl.textContent = v.title || "";
    metaEl.textContent = [v.category, formatDuration(v.duration_s)].filter(Boolean).join(" · ");
    updateLikeButton();
    playerHost.innerHTML = '<div id="video-player"></div>';
    dialog.showModal();

    try {
      const YT = await loadYouTubeApi();
      if (current !== v || !dialog.open) return;   // fermée entre-temps
      player = new YT.Player("video-player", {
        videoId: v.id,
        playerVars: { autoplay: 1, rel: 0, modestbranding: 1, playsinline: 1, origin: window.location.origin },
        events: {
          onReady: ev => { try { ev.target.playVideo(); } catch { /* autoplay refusé */ } startTick(); },
          onStateChange,
        },
      });
    } catch (err) {
      console.warn("Lecteur YouTube indisponible", err);
      playerHost.innerHTML = '<p class="empty">Le lecteur vidéo est indisponible pour le moment.</p>';
    }
  }

  // Appelée à chaque fermeture (bouton, Échap, clic sur le fond)
  function cleanup() {
    if (!current) return;
    if (isPlaying) sendEvent("pause");
    isPlaying = false;
    stopHeartbeat();
    stopTick();
    if (player) {
      try { player.stopVideo(); } catch { /* lecteur pas prêt */ }
      try { player.destroy(); } catch { /* déjà détruit */ }
    }
    player = null;
    current = null;
    playerHost.innerHTML = "";

    // Nouvelles interactions -> nouvelles recommandations (petit délai : laisse le
    // dernier événement « pause » arriver en base avant de recalculer).
    if (interacted) {
      interacted = false;
      setTimeout(loadVideos, 400);
    }
  }

  // ---------- 7. Écouteurs ----------
  grid.addEventListener("click", e => {
    const card = e.target.closest(".video-card");
    if (card) openVideo(card.dataset.videoId);
  });

  closeBtn.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); }); // clic sur le fond
  dialog.addEventListener("close", cleanup);   // couvre aussi la touche Échap

  likeBtn.addEventListener("click", () => {
    if (!current || likedVideos.has(current.id)) return;
    likedVideos.add(current.id);
    sessionStorage.setItem("likedVideos", JSON.stringify([...likedVideos]));
    updateLikeButton();
    sendEvent("like");
  });

  shareBtn.addEventListener("click", async () => {
    if (!current) return;
    const url = `https://www.youtube.com/watch?v=${encodeURIComponent(current.id)}`;
    sendEvent("share");
    try {
      await navigator.clipboard.writeText(url);
      showToast("Lien de la vidéo copié");
    } catch (err) {
      console.warn("Presse-papier indisponible", err);
      showToast("Vidéo partagée — merci !");
    }
  });

  // L'admin a changé d'algorithme depuis le sélecteur de l'accueil : mêmes règles pour les vidéos
  document.addEventListener("algorithm-changed", () => { if (!current) loadVideos(); });

  // ---------- 8. Démarrage ----------
  if (localStorage.getItem("token")) loadVideos();
})();
