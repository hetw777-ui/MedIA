// Publication YouTube Shorts / Instagram Reels / Facebook Reels, à côté de TikTok.
// S'appuie sur app.js : $, api, state, draft, draftTitle, loadPublishDraft, publish, TITLE_LIMIT.

const social = { cfg: null, picks: null, polls: {} };
const PLATFORM_NAMES = { tiktok: "TikTok", youtube: "YouTube Shorts", instagram: "Instagram Reels", facebook: "Facebook Reels" };
const PLATFORM_ORDER = ["tiktok", "youtube", "instagram", "facebook"];

try {
  social.picks = JSON.parse(localStorage.getItem("media-platforms") || "null");
} catch (error) {
  social.picks = null;
}

function el(tag, attrs = {}, text) {
  const node = document.createElement(tag);
  Object.entries(attrs).forEach(([key, value]) => {
    if (key === "className") node.className = value;
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  });
  if (text !== undefined) node.textContent = text;
  return node;
}

function platformState(name) {
  const cfg = social.cfg || {};
  if (name === "tiktok") {
    if (!state.config.tiktok_configured) return { ok: false, why: "Configuration requise (TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET)." };
    return state.config.tiktok_connected ? { ok: true } : { ok: false, why: "Connectez TikTok." };
  }
  if (name === "youtube") {
    const yt = cfg.youtube || {};
    if (!yt.configured) return { ok: false, why: "Configuration requise." };
    return yt.connected ? { ok: true } : { ok: false, why: "Connectez YouTube." };
  }
  const m = cfg.meta || {};
  if (!m.configured) return { ok: false, why: "Configuration requise." };
  if (!m.connected) return { ok: false, why: m.expired ? "Connexion Meta expirée." : "Connectez Facebook / Instagram." };
  if (!m.page_id) return { ok: false, why: "Choisissez une Page Facebook." };
  if (name === "instagram") {
    return (cfg.instagram || {}).ready ? { ok: true } : { ok: false, why: "Aucun compte Instagram professionnel lié à cette Page." };
  }
  return (cfg.facebook || {}).ready ? { ok: true } : { ok: false, why: "Page Facebook indisponible." };
}

function availablePlatforms() {
  return PLATFORM_ORDER.filter((name) => platformState(name).ok);
}

function connectButton(href, label, configured, missing) {
  if (!configured) {
    const button = el("button", { type: "button", className: "ghost", disabled: true }, "Configuration requise");
    button.title = "Variables manquantes sur Railway : " + (missing || []).join(", ");
    return button;
  }
  return el("a", { className: "button go", href }, label);
}

function disconnectButton(url) {
  const button = el("button", { type: "button", className: "ghost" }, "Déconnecter");
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await api(url, { method: "POST" });
    } catch (error) {
      showSocialNote(error.message, true);
    }
    socialRefresh();
  });
  return button;
}

function renderSocialAccounts() {
  const box = $("social-accounts");
  if (!box) return;
  box.innerHTML = "";
  const cfg = social.cfg || {};

  const yt = cfg.youtube || {};
  const ytCard = el("div", { className: "social-card", "data-platform": "youtube" });
  ytCard.append(el("h3", { className: "platform-head" }, "YouTube Shorts"));
  if (!yt.configured) {
    ytCard.append(el("p", { className: "muted" }, "Configuration requise : ajoutez " + (yt.missing || []).join(" et ") + " sur Railway."));
  } else if (yt.connected) {
    ytCard.append(el("p", { className: "ok-line" }, "Connecté" + (yt.account ? " : " + yt.account : "") + "."));
  } else {
    ytCard.append(el("p", { className: "muted" }, "Compte non connecté."));
  }
  if (yt.configured && yt.warning) ytCard.append(el("p", { className: "muted tiny" }, yt.warning));
  const ytRow = el("div", { className: "row" });
  if (yt.connected) ytRow.append(disconnectButton("/api/youtube/disconnect"));
  else ytRow.append(connectButton("/api/youtube/login", "Connecter YouTube", yt.configured, yt.missing));
  ytCard.append(ytRow);
  box.append(ytCard);

  const m = cfg.meta || {};
  const metaCard = el("div", { className: "social-card", "data-platform": "meta" });
  metaCard.append(el("h3", { className: "platform-head" }, "Instagram + Facebook"));
  if (!m.configured) {
    metaCard.append(el("p", { className: "muted" }, "Configuration requise : ajoutez " + (m.missing || []).join(" et ") + " sur Railway."));
  } else if (m.connected) {
    metaCard.append(el("p", { className: "ok-line" }, "Connecté" + (m.user ? " : " + m.user : "") + "."));
    if ((m.pages || []).length) {
      const label = el("label", {}, "Page Facebook");
      const select = el("select", { id: "meta-page" });
      if (!m.page_id) select.append(el("option", { value: "" }, "Choisir une Page…"));
      m.pages.forEach((page) => {
        const option = el("option", { value: page.id }, page.name + (page.ig_username ? " — Instagram @" + page.ig_username : " — pas d'Instagram pro lié"));
        if (page.id === m.page_id) option.selected = true;
        select.append(option);
      });
      select.addEventListener("change", async () => {
        if (!select.value) return;
        try {
          social.cfg = await api("/api/meta/select", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ page_id: select.value }),
          });
          renderSocialAccounts();
          renderPicks();
          updatePublishBox();
        } catch (error) {
          showSocialNote(error.message, true);
        }
      });
      label.append(select);
      metaCard.append(label);
    }
    const ig = cfg.instagram || {};
    const fb = cfg.facebook || {};
    metaCard.append(el("p", { className: ig.ready ? "ok-line" : "muted" }, "Instagram : " + (ig.ready ? ig.account || "prêt" : "indisponible")));
    if (!ig.ready && m.page_id) metaCard.append(el("p", { className: "muted tiny" }, m.needs_ig));
    metaCard.append(el("p", { className: fb.ready ? "ok-line" : "muted" }, "Facebook : " + (fb.ready ? "Page " + fb.account : "choisissez une Page")));
    if (m.expires_at) {
      const date = new Date(m.expires_at * 1000).toLocaleDateString("fr-CH");
      metaCard.append(el("p", { className: "muted tiny" }, "Connexion valable jusqu'au " + date + " (60 jours), puis reconnectez."));
    }
  } else {
    metaCard.append(el("p", { className: "muted" }, m.expired ? "La connexion Meta a expiré. Reconnectez." : "Compte non connecté."));
    if (m.configured) metaCard.append(el("p", { className: "muted tiny" }, m.needs_ig));
  }
  const metaRow = el("div", { className: "row" });
  if (m.connected) metaRow.append(disconnectButton("/api/meta/disconnect"));
  else metaRow.append(connectButton("/api/meta/login", m.expired ? "Reconnecter Facebook / Instagram" : "Connecter Facebook / Instagram", m.configured, m.missing));
  metaCard.append(metaRow);
  box.append(metaCard);
}

function pickedPlatforms() {
  return Array.from(document.querySelectorAll("#platform-list input:checked")).map((input) => input.value);
}

function renderPicks() {
  const list = $("platform-list");
  if (!list) return;
  const previous = social.picks;
  list.innerHTML = "";
  PLATFORM_ORDER.forEach((name) => {
    const info = platformState(name);
    const label = el("label", { className: "check pick" + (info.ok ? "" : " off") });
    const input = el("input", { type: "checkbox", value: name });
    input.disabled = !info.ok;
    input.checked = info.ok && (previous ? previous.includes(name) : true);
    input.addEventListener("change", () => {
      social.picks = pickedPlatforms();
      try {
        localStorage.setItem("media-platforms", JSON.stringify(social.picks));
      } catch (error) {
        /* stockage indisponible */
      }
      updateOptions();
    });
    label.append(input, document.createTextNode(" " + PLATFORM_NAMES[name]));
    if (!info.ok) label.append(el("span", { className: "muted tiny" }, " — " + info.why));
    list.append(label);
  });
  updateOptions();
}

function updateOptions() {
  const picked = pickedPlatforms();
  $("tiktok-opts").hidden = !picked.includes("tiktok");
  $("publish-inbox").hidden = !picked.includes("tiktok");
  $("yt-opts").hidden = !picked.includes("youtube");
  const yt = (social.cfg || {}).youtube || {};
  $("yt-note").textContent = yt.audited ? "" : (yt.warning || "");
  $("publish-direct").textContent = picked.length > 1 ? "Publier sur " + picked.length + " plateformes" : "Publier";
}

function updatePublishBox() {
  const any = availablePlatforms().length > 0;
  $("publish-box").hidden = !(state.videoId && any);
  if (state.videoId && any) loadPublishDraft();
}

function showSocialNote(text, isError) {
  const note = $("social-note");
  if (!note) return;
  note.hidden = !text;
  note.textContent = text || "";
  note.classList.toggle("error", Boolean(isError));
}

async function socialRefresh() {
  try {
    social.cfg = await api("/api/social/config");
  } catch (error) {
    if ($("social-accounts")) $("social-accounts").textContent = error.message;
    return;
  }
  renderSocialAccounts();
  renderPicks();
  updatePublishBox();
}

function resultLine(platform) {
  const list = $("social-results");
  let item = list.querySelector('[data-platform="' + platform + '"]');
  if (!item) {
    item = el("li", { "data-platform": platform });
    list.append(item);
  }
  return item;
}

function paintResult(platform, data) {
  const item = resultLine(platform);
  item.innerHTML = "";
  item.className = data.status === "FAILED" ? "error" : data.status === "DONE" ? "ok-line" : "muted";
  item.append(el("strong", {}, PLATFORM_NAMES[platform] + " : "), document.createTextNode(data.label || data.status || ""));
  if (data.detail) item.append(el("span", { className: "tiny" }, " — " + data.detail));
  if (data.url) {
    item.append(document.createTextNode(" "));
    item.append(el("a", { href: data.url, target: "_blank", rel: "noopener" }, "Voir"));
  }
}

async function pollSocial(platform, id) {
  clearTimeout(social.polls[platform]);
  try {
    const data = await api("/api/social/publishes/" + id);
    paintResult(platform, data);
    if (!data.done) social.polls[platform] = setTimeout(() => pollSocial(platform, id), 3000);
  } catch (error) {
    paintResult(platform, { status: "FAILED", label: "Suivi impossible", detail: error.message });
  }
}

async function publishSelected() {
  if (!state.videoId) {
    $("publish-status").textContent = "Générez d'abord une vidéo.";
    return;
  }
  const picked = pickedPlatforms();
  if (!picked.length) {
    $("publish-status").textContent = "Cochez au moins une plateforme.";
    return;
  }
  const length = draftTitle().length;
  if (length > TITLE_LIMIT && (picked.includes("tiktok") || picked.includes("instagram"))) {
    $("publish-status").textContent = "Légende + hashtags dépassent " + TITLE_LIMIT + " caractères (limite TikTok et Instagram).";
    return;
  }
  $("social-results").innerHTML = "";
  if (!picked.includes("tiktok")) $("publish-status").textContent = "";
  const others = picked.filter((name) => name !== "tiktok");
  if (others.length) {
    others.forEach((name) => paintResult(name, { status: "PENDING", label: "Envoi…" }));
    try {
      const sameDraft = draft.videoId === state.videoId;
      const data = await api("/api/social/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          video_id: state.videoId,
          platforms: others,
          caption: sameDraft ? draft.caption : $("caption").textContent,
          hashtags: sameDraft ? draft.tags : $("tags").textContent.split(/\s+/).filter(Boolean),
          youtube: { title: $("yt-title").value.trim(), privacy: $("yt-privacy").value },
        }),
      });
      (data.publishes || []).forEach((row) => pollSocial(row.platform, row.id));
    } catch (error) {
      others.forEach((name) => paintResult(name, { status: "FAILED", label: "Échec", detail: error.message }));
    }
  }
  if (picked.includes("tiktok")) await publish("direct");
}

(function socialBoot() {
  const params = new URLSearchParams(location.search);
  const platform = params.get("social");
  if (!platform) return;
  const names = { youtube: "YouTube", meta: "Facebook / Instagram" };
  if (params.get("connecte")) {
    showSocialNote((names[platform] || platform) + " est connecté.", false);
  } else if (params.get("erreur")) {
    showSocialNote(params.get("message") || "La connexion a échoué.", true);
  }
})();
