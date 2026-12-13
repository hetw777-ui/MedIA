"""Plan de production : LLM si une clé est présente, sinon rédacteur local (mode démo)."""

from __future__ import annotations

import json
import logging
import re

import httpx

from app.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from app.normalize import normalize_tts

log = logging.getLogger("studio.planner")

THEMES = [
    {
        "keys": ("gta", "jeu", "gaming", "playstation", "nintendo", "zelda", "mario", "fortnite"),
        "motif": "skyline",
        "name": "Nuit néon",
        "palette": {"bg": "#070614", "mid": "#2a1048", "accent": "#ff2e97", "accent2": "#3de1ff", "ink": "#f6f4fa", "gold": "#ffcb48"},
    },
    {
        "keys": ("ia", "intelligence", "robot", "chatgpt", "puce", "tech", "openai", "gpu", "logiciel"),
        "motif": "lab",
        "name": "Laboratoire clair",
        "palette": {"bg": "#061018", "mid": "#123044", "accent": "#3ec6ff", "accent2": "#7aa2ff", "ink": "#f3f7ff", "gold": "#d6ecff"},
    },
    {
        "keys": ("espace", "mars", "lune", "nasa", "étoile", "etoile", "galaxie", "fusée", "fusee"),
        "motif": "space",
        "name": "Orbite",
        "palette": {"bg": "#05060f", "mid": "#151833", "accent": "#8eb6ff", "accent2": "#f2f4ff", "ink": "#f7f8ff", "gold": "#ffe29a"},
    },
    {
        "keys": ("foot", "sport", "match", "nba", "tennis", "jo", "olymp"),
        "motif": "sport",
        "name": "Stade",
        "palette": {"bg": "#14080c", "mid": "#3a1220", "accent": "#ff3b30", "accent2": "#ffd60a", "ink": "#fff6f4", "gold": "#ffd60a"},
    },
    {
        "keys": ("cuisine", "recette", "café", "cafe", "chocolat", "restaurant", "chef"),
        "motif": "food",
        "name": "Table chaude",
        "palette": {"bg": "#1a0d08", "mid": "#5a2a18", "accent": "#ff8a3d", "accent2": "#ffd29a", "ink": "#fff8f2", "gold": "#ffd29a"},
    },
    {
        "keys": ("histoire", "guerre", "politique", "enquête", "enquete", "procès", "proces"),
        "motif": "dossier",
        "name": "Dossier",
        "palette": {"bg": "#120e09", "mid": "#3a2a16", "accent": "#e6b15a", "accent2": "#f3e6cf", "ink": "#fbf6ee", "gold": "#e6b15a"},
    },
    {
        "keys": ("argent", "bourse", "économie", "economie", "banque", "salaire", "impôt", "impot"),
        "motif": "chart",
        "name": "Courbe",
        "palette": {"bg": "#06120e", "mid": "#123528", "accent": "#3ddc97", "accent2": "#d8ffe9", "ink": "#f3fff8", "gold": "#d8ffe9"},
    },
    {
        "keys": ("nature", "climat", "forêt", "foret", "mer", "animal", "océan", "ocean"),
        "motif": "nature",
        "name": "Plein air",
        "palette": {"bg": "#07140f", "mid": "#1c4a34", "accent": "#7dffb3", "accent2": "#d6f5ff", "ink": "#f4fff8", "gold": "#e7ff8a"},
    },
    {
        "keys": ("musique", "chanson", "rap", "piano", "suno", "morceau", "album"),
        "motif": "waves",
        "name": "Encre colorée",
        "palette": {"bg": "#140818", "mid": "#4a1860", "accent": "#ff5ad1", "accent2": "#7af0ff", "ink": "#fff5fb", "gold": "#ffe56a"},
    },
]

DEFAULT_THEME = {
    "motif": "abstract",
    "name": "Formes nettes",
    "palette": {"bg": "#0c0c18", "mid": "#24243f", "accent": "#7c6bff", "accent2": "#ff5a8a", "ink": "#f6f6ff", "gold": "#ffe08a"},
}

PRODUCT_THEME = {
    "motif": "product",
    "name": "Édito produit",
    "palette": {"bg": "#14110e", "mid": "#3a3028", "accent": "#f2c14e", "accent2": "#fff4d8", "ink": "#fffaf3", "gold": "#f2c14e"},
}


def detect_theme(subject: str, agent: str) -> dict:
    if agent == "entreprise":
        return dict(PRODUCT_THEME)
    if agent == "music":
        return next(item for item in THEMES if item["motif"] == "waves")
    low = (subject or "").lower()
    for theme in THEMES:
        if any(key in low for key in theme["keys"]):
            return {k: theme[k] for k in ("motif", "name", "palette")}
    return dict(DEFAULT_THEME)


def _body_subject(subject: str) -> str:
    text = (subject or "ce sujet").strip().rstrip("?.! ")
    for prefix in ("pourquoi ", "comment ", "est-ce que ", "et si "):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    return (text[:90] or "ce sujet").strip()


def _sentences_from_subject(subject: str, agent: str, fact: str) -> list[dict]:
    raw = (subject or "ce sujet").strip()
    short = _body_subject(raw)
    titled = short[:1].upper() + short[1:]
    fact_line = ""
    if fact:
        piece = fact.split(":", 1)[-1].strip()
        sentence = piece.split(". ")[0].strip()
        if 40 < len(sentence) < 180:
            fact_line = sentence if sentence.endswith(".") else sentence + "."
    if agent == "entreprise":
        hook = raw if raw.endswith("?") else f"Et si {short} devenait votre prochain réflexe ?"
        lines = [
            hook,
            f"{titled}, montré tel qu'on a envie de l'avoir sous la main.",
            "Un détail concret, une ambiance, et l'envie de passer à l'achat.",
            f"Retenez le nom : {titled}.",
        ]
    elif agent == "music":
        lines = [titled or "Ce morceau"]
    else:
        hook = raw if raw.endswith("?") else f"Tu savais ça sur {short} ?"
        lines = [
            hook,
            f"{titled}, en une idée : le mécanisme que tout le monde survole.",
            fact_line or "Le contraste est simple : ce qu'on croit, et ce qui se passe vraiment.",
            "Garde cette image, elle suffit à raconter la suite.",
        ]
    lines = [line for line in lines if line]
    return [{"display_text": line, "tts_text": line} for line in lines]


def _brand_sentences(brand: dict) -> list[dict]:
    """Mode démo : script factuel à partir de la fiche, sans prix ni promesse inventés."""
    name = brand["name"]
    host = brand.get("host") or ""
    lines = [f"Et si {name} réglait ça pour vous ?"]
    if brand.get("tagline"):
        lines.append(f"{name} : {brand['tagline'].rstrip('.')}.")
    elif brand.get("description"):
        first = re.split(r"(?<=[.!?])\s+", brand["description"])[0]
        lines.append(first if len(first) < 180 else first[:170].rsplit(" ", 1)[0] + ".")
    offers = [o for o in brand.get("offerings") or [] if len(o) < 50][:3]
    if offers:
        lines.append("Au programme : " + ", ".join(o.lower() for o in offers) + ".")
    if brand.get("location"):
        lines.append(f"Basé à {brand['location']}.")
    items = [{"display_text": line, "tts_text": line} for line in lines]
    items.append({"display_text": f"Retrouvez {name} sur {host}.", "tts_text": f"Retrouvez {name} sur {host.replace('.', ' point ')}."})
    return items


def demo_plan(subject: str, agent: str, style: str, fact: str, duration_hint: float | None, brand: dict | None = None) -> dict:
    theme = detect_theme(subject, agent)
    sentences = _brand_sentences(brand) if brand and brand.get("ok") else _sentences_from_subject(subject, agent, fact)
    caption = _caption(subject, agent)
    hashtags = _hashtags(subject, agent)
    plan = {
        "sentences": sentences,
        "universe": {"name": theme["name"], "motif": theme["motif"], "palette": theme["palette"], "hero": subject[:28]},
        "caption": caption,
        "hashtags": hashtags,
        "duration_hint": duration_hint,
        "demo": True,
    }
    if brand and brand.get("ok"):
        from app.brand import apply_brand_to_plan

        plan = apply_brand_to_plan(plan, brand)
    return plan


def demo_sections(subject: str, agent: str, style: str, fact: str, plan: dict) -> list[tuple[str, str]]:
    uni = plan["universe"]
    script = " ".join(s["display_text"] for s in plan["sentences"])
    fact_text = fact or "Aucune source externe n'a répondu. Je n'invente pas de chiffre ni d'actualité."
    voice = (
        "Pas de clé ElevenLabs : je synthétise une voix locale pour entendre le montage. "
        "Avec une ou plusieurs clés ElevenLabs, une seule génération réussie, voix Adrian Laurent, modèle eleven_multilingual_v2. "
        "Les sigles restent collés (GTA six, pas G T A), sauf en style 8-bit où le skill demande de les épeler."
    )
    if agent == "music":
        voice = "Pas de voix-off : le morceau fourni (ou une boucle d'exemple) est la piste. Paroles cinétiques, aucun personnage."
    return [
        ("analyse", f"Sujet reçu : « {subject} ». Agent {agent}, style {style}. L'accroche est une question dès la première seconde. Les plans explicatifs changent toutes les 3 à 5 secondes. Mode démo : cette réflexion est produite localement, sans LLM."),
        ("recherche", fact_text),
        ("script", script),
        ("univers", f"Univers « {uni['name']} », motif {uni['motif']}. La palette est choisie pour ce sujet, pas un décor réutilisé tel quel. Caméras alternées : large, gros plan, plongée, plan moyen, contre-plongée, écran partagé."),
        ("voix", voice),
        ("rendu", "Rendu serveur 1080×1920, 30 images par seconde. Sous-titres centrés, au-dessus de y = 1560. Le style 8-bit part d'une grille 135×240 agrandie sans flou."),
        ("controles", "Contrôle du fichier : H.264 yuv420p, AAC 192 kb/s, faststart, mixage visé à −15 LUFS, crête sous −2 dB."),
    ]


def _caption(subject: str, agent: str) -> str:
    title = (subject or "").strip()
    if agent == "entreprise" and re.match(r"(Présenter|Présentation de) ", title):
        return "Le détail qui rassure. Retrouvez toutes les infos sur le site."
    if agent == "entreprise":
        return f"{title} — le détail qui donne envie. Dis-moi si tu testes."
    if agent == "music":
        return f"{title} en boucle. Écoute jusqu'au bout."
    return f"{title} — la version courte, sans détour."


def _hashtags(subject: str, agent: str) -> list[str]:
    base = ["#fyp", "#pourtoi", "#astuce"]
    if agent == "music":
        base = ["#musique", "#fyp", "#nouveaute"]
    elif agent == "entreprise":
        base = ["#pub", "#fyp", "#decouverte"]
    skip = {"pourquoi", "comment", "est", "dans", "avec", "pour", "cette", "votre", "présenter", "presenter", "présentation", "presentation"}
    words = re.findall(r"[A-Za-zÀ-ÿ]{4,}", subject or "")
    token = next((word for word in words if word.lower() not in skip), "")
    if token:
        base.append("#" + token.lower()[:24])
    return base[:6]


BRAND_RULES = """
Fiche entreprise (agent entreprise avec lien) :
- La vidéo présente CETTE entreprise, entièrement inspirée de sa fiche : son nom, son activité, ses produits ou services, son lieu, son ton.
- Faits exacts uniquement. N'invente ni prix, ni adresse, ni délai, ni promesse, ni avis client, ni chiffre absent de la fiche. S'il n'y a pas de prix dans la fiche, n'en cite aucun.
- La première phrase est une question liée à leur métier ou au besoin du client.
- La dernière phrase cite le nom de l'entreprise et son site (tts_text : le site se lit « nom point extension », par exemple « exemple point ch »).
- La légende contient le nom de l'entreprise et son lieu. Les hashtags incluent le nom de l'entreprise et le lieu.
- Reprends le ton indiqué dans la fiche (tutoiement ou vouvoiement compris).
"""


def _system_prompt(skill_body: str, agent: str, style: str, brand: dict | None = None) -> str:
    extra = BRAND_RULES if brand and brand.get("ok") else ""
    return f"""Tu es l'agent TikTok « {agent} », style « {style} ». Tu suis le skill ci-dessous, qui est la version actuelle modifiée par l'utilisateur.

{skill_body}

Contraintes du studio, non négociables :
- Tout est en français.
- La première phrase est une question, dite dès la première seconde.
- Phrases courtes. Pas de chiffre inventé : si un fait n'est pas dans les sources, ne le crée pas.
- display_text garde les accents et l'écriture lisible (GTA 6). tts_text peut être identique : le serveur normalise les sigles.
- Pour la musique : pas de personnage, pas de voix-off, une seule phrase qui est le titre.{extra}
- Réponds d'abord avec ta réflexion, titres exacts sur leur ligne : ## Analyse, ## Faits, ## Script, ## Univers.
- Puis une ligne seule ---JSON--- et un objet JSON sans markdown, de la forme :
{{"sentences":[{{"display_text":"...","tts_text":"..."}}],"universe":{{"name":"...","motif":"skyline|lab|space|sport|food|dossier|chart|nature|waves|abstract|product","palette":{{"bg":"#112233","mid":"#223344","accent":"#445566","accent2":"#778899","ink":"#f4f4f4","gold":"#ffcc66"}}}},"caption":"...","hashtags":["#tag"]}}
""" + (DOC_SHOTS_PROMPT if style == "ego" else "")


DOC_SHOTS_PROMPT = """
Style Documentaire HD : ajoute aussi dans le même objet JSON les clés "art" et "shots". C'est ce qui pilote le montage image par image ; le rendu suit ton découpage à la lettre.
"art": {"look": "en français, l'univers visuel inventé pour CE sujet (décors, métaphores, matières, lumière)", "style_prompt": "in English, one shared art direction for every image (e.g. 'clean cinematic 3D render, soft volumetric light, matte materials, minimal, high contrast')", "palette": {"bg":"#hex","mid":"#hex","accent":"#hex","accent2":"#hex","ink":"#hex"}}
"shots": liste ordonnée de 9 à 15 plans, chacun :
{"narration": "extrait EXACT et consécutif du script (la concaténation des narrations = tout le script, rien d'autre)",
 "shot": "wide|medium|close|insert|top|low|split|travelling",
 "move": "push_in|pull_out|pan_left|pan_right|tilt_up|tilt_down|drift|orbit",
 "visual": "in English: a concrete image for THIS idea, specific to the subject (objects, set, metaphor, light, camera angle matching 'shot'). Never generic abstract shapes. No text in the image.",
 "scene": [{"kind": "sky|sun|beam|prism|spectrum|wave|molecules|planet|horizon|orb|ring|rays|stars|cloud|mountains|city|bars|arrow|eye|grid", "x": 0.5, "y": 0.4, "size": 0.25, "color": "#hex", "color2": "#hex"}],
 "bg": ["#hex", "#hex"],
 "focus": [0.5, 0.42],
 "accent": "#hex",
 "onscreen": "1 à 3 mots clés en français (ou vide)",
 "effects": ["particles|dust|sparkle|rays|ripple|glow|flash|shake|highlight|counter"],
 "counter": {"from": 0, "to": 100, "suffix": " %"},
 "sfx": "whoosh|pop|click|impact|riser|shimmer|none",
 "transition": "cut|flash|whip|dissolve|zoom",
 "image_from": null}
Règles des plans :
- Le plan 1 est l'accroche : la question, image la plus forte, mouvement immédiat (push_in ou zoom), sfx impact.
- Chaque plan dure 3 à 5 s à la voix (environ 8 à 13 mots) ; l'accroche peut être plus courte.
- Deux plans consécutifs n'ont jamais la même valeur de plan ; utilise au moins 6 valeurs différentes sur la vidéo.
- "scene" est le décor vectoriel de secours (2 à 5 éléments) si l'image ne peut pas être générée : compose-le pour qu'il raconte la même idée.
- "focus" = où se trouve le sujet principal dans l'image (x, y de 0 à 1) ; la caméra et les effets s'y accrochent.
- "image_from" = indice (0 = premier plan) d'un plan précédent dont on recadre l'image (insert, gros plan) ; sinon null.
- "counter" uniquement si un chiffre vérifié est dit dans la narration ; sinon ne mets pas "counter" dans effects.
- Varie les effets et bruitages selon ce qui est montré ; reste sobre (2 effets max par plan).
"""


async def llm_plan(subject: str, agent: str, style: str, skill_body: str, fact: str, duration_hint: float | None, on_token, brand: dict | None = None) -> tuple[dict, str]:
    duration_note = f"{int(duration_hint)} secondes" if duration_hint else "selon le skill (35 à 45 s, ou 61 à 65 s si le sujet mérite la minute)"
    user = (
        f"Sujet : {subject}\n"
        f"Durée souhaitée : {duration_note}\n"
        f"Agent : {agent}\nStyle : {style}\n\n"
        f"Faits vérifiés (ne pas inventer au-delà) :\n{fact or 'Aucun fait externe.'}"
    )
    if brand and brand.get("ok"):
        from app.brand import brand_summary

        topic = subject or "Présenter l'entreprise"
        user = (
            f"Sujet : {topic}\n"
            f"Durée souhaitée : {duration_note}\n"
            f"Agent : {agent}\nStyle : {style}\n\n"
            f"FICHE ENTREPRISE (source : son site, faits vérifiés, ne rien inventer au-delà) :\n{brand_summary(brand)}\n"
            f"Nom exact à dire : {brand['name']}. Site : {brand.get('host')}."
        )
    raw = await _stream_chat(_system_prompt(skill_body, agent, style, brand), user, on_token)
    plan = _extract_json(raw)
    sentences = plan.get("sentences") or []
    cleaned = []
    for item in sentences:
        if isinstance(item, str):
            display = item.strip()
            tts = display
        else:
            display = str(item.get("display_text") or "").strip()
            tts = str(item.get("tts_text") or display).strip()
        if display:
            cleaned.append({"display_text": display, "tts_text": tts})
    if not cleaned:
        raise RuntimeError("Le modèle n'a pas renvoyé de script.")
    for item in cleaned:
        item["tts_text"] = normalize_tts(item["tts_text"] or item["display_text"], style)
    universe = plan.get("universe") or {}
    theme = detect_theme(subject, agent)
    if not isinstance(universe, dict):
        universe = {}
    universe.setdefault("name", theme["name"])
    universe.setdefault("motif", theme["motif"])
    palette = universe.get("palette") if isinstance(universe.get("palette"), dict) else {}
    theme["palette"].update({k: v for k, v in palette.items() if isinstance(v, str) and v.startswith("#") and len(v) == 7})
    universe["palette"] = theme["palette"]
    hashtags = plan.get("hashtags") or _hashtags(subject, agent)
    if isinstance(hashtags, str):
        hashtags = re.findall(r"#\w+", hashtags, flags=re.UNICODE)
    result = {
        "sentences": cleaned,
        "art": plan.get("art") if isinstance(plan.get("art"), dict) else {},
        "raw_shots": plan.get("shots") if isinstance(plan.get("shots"), list) else [],
        "universe": universe,
        "caption": str(plan.get("caption") or _caption(subject, agent)),
        "hashtags": [h if str(h).startswith("#") else f"#{h}" for h in hashtags][:8],
        "duration_hint": duration_hint,
        "demo": False,
    }
    if brand and brand.get("ok"):
        from app.brand import apply_brand_to_plan

        result = apply_brand_to_plan(result, brand)
    return result, raw


def _extract_json(raw: str) -> dict:
    chunk = raw.split("---JSON---", 1)[-1] if "---JSON---" in raw else raw
    match = re.search(r"\{[\s\S]*\}\s*$", chunk.strip())
    if not match:
        match = re.search(r"\{[\s\S]*\}", chunk)
    if not match:
        raise RuntimeError("Réponse du modèle sans JSON.")
    return json.loads(match.group(0))


async def _stream_chat(system: str, user: str, on_token) -> str:
    url = f"{LLM_BASE_URL}/chat/completions"
    payload = {
        "model": LLM_MODEL,
        "temperature": 0.7,
        "stream": True,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"}
    parts: list[str] = []
    async with httpx.AsyncClient(timeout=180) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as response:
            if response.status_code >= 300:
                body = await response.aread()
                raise RuntimeError(f"LLM {response.status_code}: {body[:300].decode('utf-8', 'replace')}")
            async for line in response.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = (((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")) or ""
                if delta:
                    parts.append(delta)
                    if on_token:
                        await on_token(delta)
    text = "".join(parts).strip()
    if text:
        return text
    # Certains fournisseurs ignorent le flux : second essai sans stream.
    payload["stream"] = False
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(url, headers=headers, json=payload)
    response.raise_for_status()
    text = response.json()["choices"][0]["message"]["content"]
    if on_token:
        await on_token(text)
    return text
