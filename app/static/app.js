const state = {
  agent: "videos",
  style: "ego",
  skills: [],
  config: {},
  videoId: null,
  publishId: null,
};

const $ = (id) => document.getElementById(id);

const STEP_TITLES = {
  analyse: "Compréhension du sujet",
  recherche: "Recherche & angles",
  script: "Structure du script",
  univers: "Univers visuel",
  voix: "Voix",
  rendu: "Génération du contenu",
  controles: "Contrôles",
};

async function api(url, options = {}) {
  const response = await fetch(url, options);
  if (response.status === 401 && !url.endsWith("/api/login")) {
    showLogin();
    throw new Error("Connexion requise.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Erreur");
  return data;
}

function showLogin() {
  $("login").hidden = false;
  $("shell").hidden = true;
}

function showApp() {
  $("login").hidden = true;
  $("shell").hidden = false;
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").hidden = true;
  try {
    await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: $("password").value }),
    });
    await boot();
  } catch (error) {
    $("login-error").hidden = false;
    $("login-error").textContent = error.message;
  }
});

$("logout").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" });
  showLogin();
});

document.querySelectorAll("[data-view]").forEach((button) => {
  button.addEventListener("click", () => openView(button.dataset.view));
});

function openView(name) {
  document.querySelectorAll(".view").forEach((view) => {
    view.hidden = view.id !== `view-${name}`;
  });
  document.querySelectorAll(".tabs button").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === name);
  });
  if (name === "history") loadHistory();
  if (name === "skills") renderSkillList();
  if (name === "tiktok") loadTikTok();
  if (name === "settings") loadAccounts();
}

document.querySelectorAll(".agent").forEach((button) => {
  button.addEventListener("click", () => {
    state.agent = button.dataset.agent;
    document.querySelectorAll(".agent").forEach((item) => item.classList.toggle("active", item === button));
    $("styles").hidden = state.agent !== "videos";
    $("music-fields").hidden = state.agent !== "music";
    updateCompanyField();
    if (state.agent === "music") state.style = "music";
    if (state.agent === "entreprise") state.style = "entreprise";
    if (state.agent === "videos") state.style = document.querySelector(".chip.active").dataset.style;
    fillSkills();
    if (!$("ideas-panel").hidden) loadIdeas(false);
  });
});

document.querySelectorAll(".chip").forEach((button) => {
  button.addEventListener("click", () => {
    state.style = button.dataset.style;
    document.querySelectorAll(".chip").forEach((item) => item.classList.toggle("active", item === button));
    fillSkills();
  });
});

const COMPANY_KEY = "media.companyUrl";

function normalizeCompanyUrl(value) {
  let text = (value || "").trim();
  if (!text) return "";
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) text = "https://" + text;
  const url = new URL(text);
  if (!["http:", "https:"].includes(url.protocol) || !url.hostname.includes(".")) throw new Error("adresse");
  return url.href;
}

function updateCompanyField() {
  const on = state.agent === "entreprise";
  $("company-row").hidden = !on;
  const subject = $("subject");
  subject.required = !on;
  subject.placeholder = on ? "Sujet de la pub (facultatif si un lien est donné)…" : "Décris ton sujet…";
  if (on && !$("company-url").value) {
    const last = sessionStorage.getItem(COMPANY_KEY) || localStorage.getItem(COMPANY_KEY) || "";
    if (last) $("company-url").value = last;
  }
}

$("company-url").addEventListener("input", () => {
  const value = $("company-url").value.trim();
  const hint = $("company-hint");
  if (!value) {
    hint.textContent = "Le site sert de source : nom, services, ton, couleurs, logo. Sujet facultatif si un lien est donné.";
    hint.classList.remove("bad");
    return;
  }
  try {
    normalizeCompanyUrl(value);
    hint.textContent = "Adresse valide.";
    hint.classList.remove("bad");
  } catch (_error) {
    hint.textContent = "Adresse invalide : exemple https://www.monentreprise.ch";
    hint.classList.add("bad");
  }
});

function fillSkills() {
  const select = $("skill");
  const rows = state.skills.filter((skill) => skill.agent === state.agent);
  select.innerHTML = "";
  rows.forEach((skill) => {
    const option = document.createElement("option");
    option.value = skill.id;
    option.textContent = skill.name;
    if (skill.style === state.style && skill.builtin) option.selected = true;
    select.appendChild(option);
  });
}

let ideasSource = null;
let ideasTicket = 0;

function loadIdeas(refresh) {
  if (ideasSource) ideasSource.close();
  const ticket = ++ideasTicket;
  const button = $("ideas-btn");
  button.disabled = true;
  button.textContent = "Recherche…";
  $("ideas-panel").hidden = false;
  $("ideas-list").innerHTML = "";
  $("ideas-think").textContent = "";
  $("ideas-note").textContent = "";
  const params = new URLSearchParams({ agent: state.agent, stream: "1" });
  if (refresh) params.set("refresh", "1");
  const source = new EventSource(`/api/ideas?${params}`);
  ideasSource = source;
  let done = false;
  const finish = () => {
    if (ticket !== ideasTicket) return;
    button.disabled = false;
    button.textContent = "Idées";
  };
  source.onmessage = (message) => {
    if (ticket !== ideasTicket) return;
    const event = JSON.parse(message.data);
    if (event.type === "token" && event.text) {
      const box = $("ideas-think");
      box.textContent += (box.textContent ? "\n" : "") + event.text;
    }
    if (event.type === "ideas") {
      done = true;
      source.close();
      renderIdeas(event);
      finish();
    }
    if (event.type === "error") {
      done = true;
      source.close();
      $("ideas-note").textContent = event.message || "Impossible de charger les idées.";
      finish();
    }
  };
  source.onerror = () => {
    source.close();
    if (done || ticket !== ideasTicket) return;
    done = true;
    if (!$("ideas-list").childElementCount) {
      $("ideas-note").textContent = "La recherche a été interrompue.";
    }
    finish();
  };
}

function renderIdeas(data) {
  $("ideas-panel").hidden = false;
  const bits = [];
  if (data.label) bits.push(data.label);
  if (data.cached) bits.push("en cache, moins d'une heure");
  $("ideas-note").textContent = bits.join(" · ");
  const list = $("ideas-list");
  list.innerHTML = "";
  (data.ideas || []).forEach((idea) => {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "idea";
    const title = document.createElement("strong");
    title.textContent = idea.title || "";
    const hook = document.createElement("span");
    hook.className = "hook";
    hook.textContent = idea.hook || "";
    const why = document.createElement("span");
    why.className = "why";
    why.textContent = idea.why || "";
    const meta = document.createElement("span");
    meta.className = "meta";
    const pill = document.createElement("span");
    pill.className = "pill";
    pill.textContent = idea.duration || "";
    meta.appendChild(pill);
    if (idea.source_url) {
      const link = document.createElement("a");
      link.href = idea.source_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = idea.source_name || "Source";
      link.addEventListener("click", (event) => event.stopPropagation());
      meta.appendChild(link);
    }
    card.append(title, hook, why, meta);
    card.addEventListener("click", () => {
      $("subject").value = idea.subject || idea.hook || idea.title || "";
      $("subject").focus();
    });
    list.appendChild(card);
  });
}

$("ideas-btn").addEventListener("click", () => loadIdeas(false));
$("ideas-refresh").addEventListener("click", () => loadIdeas(true));

$("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("go");
  button.disabled = true;
  $("result").hidden = true;
  $("live").hidden = false;
  $("stream-flag").hidden = false;
  $("steps").innerHTML = "";
  $("job-bar").style.width = "0%";
  try {
    const form = new FormData();
    form.set("agent", state.agent);
    form.set("style", state.style);
    form.set("subject", $("subject").value.trim());
    if (state.agent === "entreprise") {
      const raw = $("company-url").value.trim();
      if (raw) {
        let clean;
        try {
          clean = normalizeCompanyUrl(raw);
        } catch (_error) {
          throw new Error("Lien de l'entreprise invalide : exemple https://www.monentreprise.ch");
        }
        form.set("company_url", clean);
        sessionStorage.setItem(COMPANY_KEY, clean);
        localStorage.setItem(COMPANY_KEY, clean);
      } else if (!$("subject").value.trim()) {
        throw new Error("Indiquez un sujet ou le lien de l'entreprise.");
      }
    }
    form.set("skill_id", $("skill").value);
    form.set("duration", $("duration").value.trim());
    form.set("lyrics", $("lyrics").value);
    const file = $("audio").files[0];
    if (file) form.set("audio", file);
    const job = await api("/api/jobs", { method: "POST", body: form });
    await follow(job.job_id);
  } catch (error) {
    addStep("analyse", STEP_TITLES.analyse);
    stepText("analyse", error.message);
  } finally {
    button.disabled = false;
    $("stream-flag").hidden = true;
  }
});

function addStep(id, title) {
  if (document.getElementById(`step-${id}`)) return;
  const item = document.createElement("li");
  item.className = "step";
  item.id = `step-${id}`;
  const icon = document.createElement("span");
  icon.className = `step-ico ${id}`;
  icon.setAttribute("aria-hidden", "true");
  const body = document.createElement("div");
  const heading = document.createElement("h3");
  heading.textContent = title;
  const text = document.createElement("p");
  body.append(heading, text);
  item.append(icon, body);
  $("steps").appendChild(item);
}

function paintJobBar(extra = 0) {
  const nodes = [...document.querySelectorAll("#steps .step")];
  if (!nodes.length) return;
  const done = nodes.filter((node) => node.classList.contains("done")).length;
  const value = Math.max(0, Math.min(1, (done + extra) / nodes.length));
  $("job-bar").style.width = `${Math.round(value * 100)}%`;
}

function stepText(id, text) {
  const node = document.querySelector(`#step-${id} p`);
  if (node) node.textContent += text;
}

function follow(jobId) {
  return new Promise((resolve) => {
    const source = new EventSource(`/api/jobs/${jobId}/events`);
    source.onmessage = (message) => {
      const event = JSON.parse(message.data);
      if (event.type === "start") {
        event.steps.forEach((step) => addStep(step.id, step.title));
      }
      if (event.type === "step") {
        addStep(event.step, STEP_TITLES[event.step] || event.step);
        const node = document.getElementById(`step-${event.step}`);
        node.classList.remove("running", "done");
        node.classList.add(event.status);
        paintJobBar();
      }
      if (event.type === "token") {
        addStep(event.step, STEP_TITLES[event.step] || event.step);
        stepText(event.step, event.text);
        const box = document.getElementById(`step-${event.step}`);
        box.classList.add("running");
        box.scrollIntoView({ block: "nearest" });
      }
      if (event.type === "progress") paintJobBar(Number(event.value) || 0);
      if (event.type === "done") {
        source.close();
        showVideo(event);
        resolve();
      }
      if (event.type === "error") {
        source.close();
        addStep("controles", STEP_TITLES.controles);
        stepText("controles", event.message);
        resolve();
      }
    };
    source.onerror = () => {
      source.close();
      resolve();
    };
  });
}

function showVideo(event) {
  state.videoId = event.video_id;
  $("pub-caption").dataset.ready = "0";
  $("result").hidden = false;
  if ($("phone-empty")) $("phone-empty").hidden = true;
  const player = $("player");
  player.controls = true;
  player.src = `/api/videos/${event.video_id}/file?t=${Date.now()}`;
  $("script").textContent = event.script || "";
  $("caption").textContent = event.caption || "";
  $("tags").textContent = (event.hashtags || []).join(" ");
  $("download").href = `/api/videos/${event.video_id}/file`;
  $("download").setAttribute("download", `tiktok-${event.video_id}.mp4`);
  $("stills").innerHTML = "";
  for (let i = 0; i < (event.stills || 0); i += 1) {
    const img = document.createElement("img");
    img.src = `/api/videos/${event.video_id}/stills/still_${i}.jpg`;
    img.alt = `Plan ${i + 1}`;
    $("stills").appendChild(img);
  }
  $("result").scrollIntoView({ behavior: "smooth", block: "start" });
}

document.querySelectorAll("[data-copy]").forEach((button) => {
  button.addEventListener("click", async () => {
    const map = { script: "script", caption: "caption", tags: "tags" };
    const text = $(map[button.dataset.copy]).textContent;
    await navigator.clipboard.writeText(text);
    button.textContent = "Copié";
    setTimeout(() => { button.textContent = "Copier"; }, 1200);
  });
});

$("to-tiktok").addEventListener("click", () => openView("tiktok"));

async function loadHistory() {
  const data = await api("/api/videos");
  const box = $("history");
  box.innerHTML = "";
  if (!data.videos.length) {
    box.innerHTML = "<p class='lead'>Aucune vidéo pour l'instant.</p>";
    return;
  }
  data.videos.forEach((video) => {
    const article = document.createElement("article");
    const when = new Date(video.created_at * 1000).toLocaleString("fr-CH");
    article.innerHTML = `<strong>${video.subject}</strong><p class="muted">${video.agent} · ${video.style} · ${video.status} · ${when}</p>`;
    article.addEventListener("click", () => {
      openView("studio");
      showVideo({
        video_id: video.id,
        script: video.script,
        caption: video.caption,
        hashtags: video.hashtags,
        stills: 0,
      });
    });
    box.appendChild(article);
  });
}

function renderSkillList() {
  const box = $("skill-list");
  box.innerHTML = "";
  state.skills.forEach((skill) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${skill.name} · ${skill.agent}`;
    button.addEventListener("click", () => openSkill(skill.id));
    box.appendChild(button);
  });
}

async function openSkill(id) {
  const skill = await api(`/api/skills/${id}`);
  $("editor").hidden = false;
  $("editor").dataset.id = skill.id;
  $("skill-name").value = skill.name;
  $("skill-body").value = skill.body;
  $("skill-status").textContent = "";
}

$("skill-save").addEventListener("click", async () => {
  const id = $("editor").dataset.id;
  const saved = await api(`/api/skills/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: $("skill-name").value, body: $("skill-body").value }),
  });
  $("skill-status").textContent = "Enregistré. La prochaine vidéo utilisera ce texte.";
  const index = state.skills.findIndex((skill) => skill.id === saved.id);
  if (index >= 0) state.skills[index] = saved;
  renderSkillList();
  fillSkills();
});

$("skill-duplicate").addEventListener("click", async () => {
  const id = $("editor").dataset.id;
  const copy = await api("/api/skills", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ duplicate_of: id }),
  });
  state.skills.push(copy);
  renderSkillList();
  fillSkills();
  openSkill(copy.id);
});

$("new-skill").addEventListener("submit", async (event) => {
  event.preventDefault();
  const created = await api("/api/skills", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: $("new-name").value,
      agent: $("new-agent").value,
      body: $("new-body").value,
    }),
  });
  state.skills.push(created);
  $("new-name").value = "";
  $("new-body").value = "";
  renderSkillList();
  fillSkills();
  openSkill(created.id);
});

async function loadTikTok() {
  const config = state.config;
  $("audit-note").textContent = config.audited
    ? "Application auditée : les niveaux de confidentialité proposés par TikTok sont disponibles."
    : (config.unaudited_message || "Application non auditée : publication directe limitée au privé.");
  if (!config.tiktok_configured) {
    $("tiktok-state").textContent = "Ajoutez TIKTOK_CLIENT_KEY et TIKTOK_CLIENT_SECRET pour activer la connexion.";
    $("tiktok-login").hidden = true;
    $("tiktok-off").hidden = true;
    socialAfterTikTok();
    return;
  }
  $("tiktok-login").hidden = false;
  $("tiktok-off").hidden = !config.tiktok_connected;
  $("tiktok-state").textContent = config.tiktok_connected
    ? "Compte TikTok connecté."
    : "Compte non connecté. La redirection OAuth revient sur cette adresse.";
  $("publish-box").hidden = !(config.tiktok_connected && state.videoId);
  if (config.tiktok_connected && state.videoId) loadPublishDraft();
  socialAfterTikTok();
  if (config.tiktok_connected) {
    try {
      const creator = await api("/api/tiktok/creator");
      $("creator-line").textContent = creator.nickname ? `Compte : ${creator.nickname}` : (creator.error || "");
      const select = $("privacy");
      select.innerHTML = "";
      const options = creator.options.length ? creator.options : ["SELF_ONLY"];
      options.forEach((value) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = (creator.labels && creator.labels[value]) || value;
        if (!config.audited && value !== "SELF_ONLY") option.disabled = true;
        select.appendChild(option);
      });
      if (!config.audited) select.value = "SELF_ONLY";
    } catch (error) {
      $("creator-line").textContent = error.message;
    }
  }
}

// YouTube / Instagram / Facebook : voir social.js (cartes de connexion, cases à cocher, publication multiple).
function socialAfterTikTok() {
  if (typeof socialRefresh === "function") socialRefresh();
}

const TITLE_LIMIT = 2200;
const draft = { videoId: null, caption: "", tags: [], suggestions: [], timer: null, loading: false };

function normTag(raw) {
  const text = String(raw || "").normalize("NFC").trim().replace(/^#+/, "").replace(/[^\p{L}\p{N}_]/gu, "").toLowerCase().slice(0, 30);
  return text ? "#" + text : "";
}

function addTags(raw) {
  const parts = String(raw || "").split(/[\s,]+/);
  let added = false;
  parts.forEach((part) => {
    const tag = normTag(part);
    if (tag && !draft.tags.includes(tag)) {
      draft.tags.push(tag);
      added = true;
    }
  });
  if (added) {
    draft.suggestions = draft.suggestions.filter((tag) => !draft.tags.includes(tag));
    renderDraft(true);
  }
}

function draftTitle() {
  return [draft.caption.trim(), draft.tags.join(" ")].filter(Boolean).join(" ").trim();
}

function renderDraft(save) {
  const box = $("pub-tags");
  box.innerHTML = "";
  draft.tags.forEach((tag) => {
    const chip = document.createElement("span");
    chip.className = "chip-tag";
    chip.append(document.createTextNode(tag));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.setAttribute("aria-label", "Retirer " + tag);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      draft.tags = draft.tags.filter((item) => item !== tag);
      renderDraft(true);
    });
    chip.append(remove);
    box.append(chip);
  });
  const suggest = $("pub-suggest");
  suggest.innerHTML = "";
  draft.suggestions.filter((tag) => !draft.tags.includes(tag)).forEach((tag) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip-tag";
    chip.textContent = "+ " + tag;
    chip.addEventListener("click", () => addTags(tag));
    suggest.append(chip);
  });
  const length = draftTitle().length;
  const count = $("pub-count");
  count.textContent = length + " / " + TITLE_LIMIT + (length > TITLE_LIMIT ? " : trop long pour TikTok" : "");
  count.classList.toggle("over", length > TITLE_LIMIT);
  $("publish-direct").disabled = length > TITLE_LIMIT;
  if (save) scheduleDraftSave();
}

function scheduleDraftSave() {
  clearTimeout(draft.timer);
  const videoId = draft.videoId;
  draft.timer = setTimeout(async () => {
    try {
      const data = await api("/api/videos/" + videoId + "/publish-draft", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ caption: draft.caption, hashtags: draft.tags }),
      });
      if (videoId === draft.videoId) {
        draft.suggestions = data.suggestions || draft.suggestions;
        $("pub-draft-note").textContent = "Modifications enregistrées pour cette vidéo.";
        renderDraft(false);
      }
    } catch (error) {
      $("pub-draft-note").textContent = "Enregistrement impossible : " + error.message;
    }
  }, 700);
}

async function loadPublishDraft() {
  if (!state.videoId || draft.loading || (draft.videoId === state.videoId && $("pub-caption").dataset.ready === "1")) return;
  draft.loading = true;
  const videoId = state.videoId;
  $("pub-draft-note").textContent = "Préparation de la légende…";
  try {
    const data = await api("/api/videos/" + videoId + "/publish-draft");
    if (videoId !== state.videoId) return;
    draft.videoId = videoId;
    draft.caption = data.caption || "";
    draft.tags = data.hashtags || [];
    draft.suggestions = data.suggestions || [];
    $("pub-caption").value = draft.caption;
    $("pub-caption").dataset.ready = "1";
    const origin = { "modifiée": "Légende modifiée précédemment.", "génération": "Légende et hashtags produits à la génération.", grok: "Légende proposée par Grok.", local: "Légende proposée à partir du script." };
    $("pub-draft-note").textContent = origin[data.source] || "";
    renderDraft(false);
  } catch (error) {
    $("pub-draft-note").textContent = error.message;
  } finally {
    draft.loading = false;
  }
}

$("pub-caption").addEventListener("input", () => {
  draft.caption = $("pub-caption").value;
  renderDraft(true);
});
$("pub-tag-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === "," || event.key === " ") {
    event.preventDefault();
    addTags($("pub-tag-input").value);
    $("pub-tag-input").value = "";
  } else if (event.key === "Backspace" && !$("pub-tag-input").value && draft.tags.length) {
    draft.tags.pop();
    renderDraft(true);
  }
});
$("pub-tag-input").addEventListener("blur", () => {
  if ($("pub-tag-input").value.trim()) {
    addTags($("pub-tag-input").value);
    $("pub-tag-input").value = "";
  }
});

async function publish(mode) {
  if (!state.videoId) {
    $("publish-status").textContent = "Générez d'abord une vidéo.";
    return;
  }
  if (draftTitle().length > TITLE_LIMIT && mode === "direct") {
    $("publish-status").textContent = "Légende + hashtags dépassent " + TITLE_LIMIT + " caractères.";
    return;
  }
  $("publish-status").textContent = "Envoi…";
  try {
    const data = await api(`/api/videos/${state.videoId}/publish`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        privacy: $("privacy").value,
        disable_comment: $("disable-comment").checked,
        caption: draft.videoId === state.videoId ? draft.caption : $("caption").textContent,
        hashtags: draft.videoId === state.videoId ? draft.tags : $("tags").textContent.split(/\s+/).filter(Boolean),
      }),
    });
    state.publishId = data.id;
    if (data.warning) $("publish-status").textContent = data.warning;
    pollPublish();
  } catch (error) {
    $("publish-status").textContent = error.message;
  }
}

async function pollPublish() {
  if (!state.publishId) return;
  const data = await api(`/api/publishes/${state.publishId}`);
  $("publish-status").textContent = `${data.label}${data.detail ? " — " + data.detail : ""}`;
  if (!["PUBLISH_COMPLETE", "FAILED", "SEND_TO_USER_INBOX"].includes(data.status)) {
    setTimeout(pollPublish, 2500);
  }
}

$("publish-direct").addEventListener("click", () => (typeof publishSelected === "function" ? publishSelected() : publish("direct")));
$("publish-inbox").addEventListener("click", () => publish("inbox"));
$("tiktok-off").addEventListener("click", async () => {
  await api("/api/tiktok/disconnect", { method: "POST" });
  state.config.tiktok_connected = false;
  loadTikTok();
});

const VOICE_LABEL = {
  ready: "Voix Adrian Laurent disponible",
  added: "Voix Adrian Laurent ajoutée à ce compte",
  missing: "Voix Adrian Laurent introuvable dans la bibliothèque",
  invalid: "Clé refusée",
  quota: "Quota épuisé",
  plan: "Voix présente mais synthèse refusée par ElevenLabs (offre insuffisante)",
  rate: "Trop de requêtes",
  unknown: "Voix non vérifiée",
  refused: "Ajout de la voix bibliothèque refusé",
  missing: "Voix introuvable dans la bibliothèque",
};

async function loadCredits() {
  const card = $("credits");
  if (!card) return;
  try {
    const data = await api("/api/elevenlabs/accounts");
    const known = (data.accounts || []).filter((account) => typeof account.remaining_characters === "number");
    if (!known.length) {
      card.hidden = true;
      return;
    }
    const remaining = known.reduce((sum, account) => sum + account.remaining_characters, 0);
    const limits = known.filter((account) => typeof account.character_limit === "number");
    const limit = limits.reduce((sum, account) => sum + account.character_limit, 0);
    card.hidden = false;
    $("credits-left").textContent = remaining.toLocaleString("fr-CH");
    if (limit > 0) {
      $("credits-limit").textContent = ` / ${limit.toLocaleString("fr-CH")}`;
      $("credits-bar").style.width = `${Math.max(0, Math.min(100, (remaining / limit) * 100))}%`;
    } else {
      $("credits-limit").textContent = " caractères";
      $("credits-bar").style.width = "100%";
    }
  } catch {
    card.hidden = true;
  }
}

async function loadAccounts() {
  const box = $("accounts");
  box.innerHTML = "<p class='lead'>Lecture des comptes…</p>";
  try {
    const data = await api("/api/elevenlabs/accounts");
    box.innerHTML = "";
    if (!data.accounts.length) {
      box.innerHTML = "<p class='lead'>Aucune clé. Renseignez ELEVENLABS_API_KEYS (liste séparée par des virgules) ou ELEVENLABS_API_KEY.</p>";
      return;
    }
    data.accounts.forEach((account) => {
      const article = document.createElement("article");
      const credits = account.remaining_characters == null
        ? (account.detail || "Crédits non communiqués par l'API.")
        : `${account.remaining_characters.toLocaleString("fr-CH")} caractères restants` + (account.character_limit ? ` sur ${account.character_limit.toLocaleString("fr-CH")}` : "");
      const voice = [VOICE_LABEL[account.voice] || "", account.detail || ""].filter(Boolean).join(" — ");
      article.innerHTML = `<strong>Compte ${account.index}</strong><p class="muted">${credits}</p><p class="muted">${voice}</p>`;
      box.appendChild(article);
    });
    loadCredits();
  } catch (error) {
    box.innerHTML = `<p class="error">${error.message}</p>`;
  }
}

async function boot() {
  await api("/api/me");
  state.config = await api("/api/config");
  state.skills = (await api("/api/skills")).skills;
  showApp();
  $("mode-label").textContent = state.config.demo ? "Mode démo" : "Clés actives";
  $("demo-banner").hidden = !state.config.demo;
  $("demo-banner").textContent = state.config.demo
    ? "Mode démo : pas de clé LLM. La réflexion est simulée et la vidéo est rendue ici, sur le serveur. Avec les clés, le même écran écrit un vrai script et une vraie voix."
    : "";
  if (state.config.default_password) {
    $("demo-banner").hidden = false;
    $("demo-banner").textContent += " Mot de passe local par défaut : changez APP_PASSWORD avant toute mise en ligne.";
  }
  fillSkills();
  loadCredits();
  const params = new URLSearchParams(location.search);
  if (params.get("vue")) openView(params.get("vue"));
  if (params.get("erreur") && $("tiktok-error") && !params.get("social")) {
    $("tiktok-error").hidden = false;
    $("tiktok-error").textContent = params.get("message") || "La connexion TikTok a échoué.";
  }
}

boot().catch(() => showLogin());
