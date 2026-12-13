"""Fiche entreprise : lecture sûre d'un site web, puis résumé de marque pour le script et l'image.

Sécurité (SSRF) : seules les adresses publiques sont jointes. Chaque redirection est revérifiée,
la taille et le temps sont plafonnés, et l'adresse réellement connectée est contrôlée avant de lire le corps.
"""

from __future__ import annotations

import asyncio
import colorsys
import io
import ipaddress
import json
import logging
import re
import socket
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

log = logging.getLogger("studio.brand")

USER_AGENT = "MedIA/1.0 (+https://github.com/hetw777-ui/MedIA; brand-inspiration reader)"
ALLOWED_PORTS = {None, 80, 443, 8080, 8443}
MAX_HTML = 1_500_000
MAX_CSS = 400_000
MAX_IMAGE = 3_000_000
MAX_REDIRECTS = 5
TIMEOUT = 10.0
MAX_URL = 300


class UnsafeURL(ValueError):
    """Adresse refusée : schéma, port, identifiants ou adresse interne."""


class FetchError(RuntimeError):
    pass


# ---------------------------------------------------------------- SSRF

def ip_is_public(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified or getattr(ip, "is_site_local", False)
    ) and ip.is_global


def normalize_url(raw: str) -> str:
    """Retourne une URL http(s) propre, ou lève UnsafeURL. Ne résout pas le DNS."""
    text = (raw or "").strip()
    if not text:
        raise UnsafeURL("Adresse vide.")
    if len(text) > MAX_URL:
        raise UnsafeURL("Adresse trop longue.")
    if "://" not in text:
        text = "https://" + text
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeURL("Seules les adresses http et https sont acceptées.")
    if parsed.username or parsed.password:
        raise UnsafeURL("Les adresses avec identifiants sont refusées.")
    host = (parsed.hostname or "").strip(".").lower()
    if not host or " " in host:
        raise UnsafeURL("Adresse invalide.")
    try:
        port = parsed.port
    except ValueError:
        raise UnsafeURL("Port invalide.")
    if port not in ALLOWED_PORTS:
        raise UnsafeURL("Port refusé.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
        if host in {"localhost"} or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
            raise UnsafeURL("Adresse interne refusée.")
        if "." not in host:
            raise UnsafeURL("Nom de domaine incomplet.")
    if literal is not None and not ip_is_public(host):
        raise UnsafeURL("Adresse IP interne refusée.")
    netloc = host if parsed.port is None else f"{host}:{parsed.port}"
    if ":" in host:
        netloc = f"[{host}]" + (f":{parsed.port}" if parsed.port else "")
    return urlunparse((parsed.scheme, netloc, parsed.path or "/", "", parsed.query, ""))


async def resolve_host(host: str) -> list[str]:
    """Toutes les adresses d'un nom. Séparé pour pouvoir être remplacé dans les tests."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


async def assert_public(url: str) -> str:
    clean = normalize_url(url)
    host = urlparse(clean).hostname or ""
    try:
        ipaddress.ip_address(host)
        return clean
    except ValueError:
        pass
    try:
        addresses = await resolve_host(host)
    except OSError:
        raise FetchError("Nom de domaine introuvable.")
    if not addresses:
        raise FetchError("Nom de domaine introuvable.")
    for address in addresses:
        if not ip_is_public(address):
            raise UnsafeURL("Ce nom pointe vers une adresse interne : refusé.")
    return clean


def _peer_ip(response: httpx.Response) -> str:
    stream = response.extensions.get("network_stream") if hasattr(response, "extensions") else None
    if stream is None:
        return ""
    try:
        info = stream.get_extra_info("server_addr")
    except Exception:
        return ""
    return str(info[0]) if info else ""


async def safe_get(client: httpx.AsyncClient, url: str, max_bytes: int, accept: str = "*/*") -> tuple[str, int, str, bytes]:
    """GET avec redirections vérifiées. Retourne (url finale, statut, content-type, corps plafonné)."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        current = await assert_public(current)
        async with client.stream("GET", current, headers={"User-Agent": USER_AGENT, "Accept": accept}, follow_redirects=False) as response:
            peer = _peer_ip(response)
            if peer and not ip_is_public(peer):
                raise UnsafeURL("Connexion à une adresse interne refusée.")
            if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("location"):
                current = urljoin(current, response.headers["location"])
                continue
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes * 2:
                raise FetchError("Fichier trop volumineux.")
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size >= max_bytes:
                    break
            return current, response.status_code, response.headers.get("content-type", ""), b"".join(chunks)[:max_bytes]
    raise FetchError("Trop de redirections.")


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT), limits=httpx.Limits(max_connections=6))


# ---------------------------------------------------------------- HTML

SKIP_TEXT = {"script", "style", "noscript", "svg", "template", "head", "iframe"}


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.lang = ""
        self.meta: dict[str, str] = {}
        self.icons: list[tuple[str, str]] = []
        self.stylesheets: list[str] = []
        self.inline_css: list[str] = []
        self.headings: list[tuple[str, str]] = []
        self.lines: list[str] = []
        self.images: list[dict] = []
        self.links: list[tuple[str, str]] = []
        self.jsonld: list[str] = []
        self.scripts: list[str] = []
        self.address_text: list[str] = []
        self._stack: list[str] = []
        self._buf: list[str] = []
        self._heading: str | None = None
        self._link_href: str | None = None
        self._link_text: list[str] = []
        self._capture: str | None = None
        self._style_ok = True
        self._address = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        self._stack.append(tag)
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self._capture = "title"
            self._buf = []
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and "content" in a:
                self.meta.setdefault(key, a["content"].strip())
        elif tag == "link":
            rel = a.get("rel", "").lower()
            href = a.get("href", "")
            if "icon" in rel and href:
                self.icons.append((href, a.get("sizes", "")))
            elif "stylesheet" in rel and href:
                self.stylesheets.append(href)
        elif tag == "style":
            self._capture = "style"
            self._style_ok = not (a.get("id", "").startswith(("wp-", "classic-theme")))
            self._buf = []
        elif tag == "script":
            kind = a.get("type", "").lower()
            if "ld+json" in kind:
                self._capture = "jsonld"
                self._buf = []
            elif a.get("src"):
                self.scripts.append(a["src"])
        elif tag == "img":
            src = a.get("src") or a.get("data-src") or a.get("data-lazy-src") or ""
            if not src and a.get("srcset"):
                src = a["srcset"].split(",")[0].strip().split(" ")[0]
            if src:
                self.images.append({
                    "src": src, "alt": a.get("alt", ""), "width": a.get("width", ""),
                    "height": a.get("height", ""), "cls": a.get("class", ""), "id": a.get("id", ""),
                    "in_header": "header" in self._stack or "nav" in self._stack,
                })
        elif tag == "a":
            self._link_href = a.get("href", "")
            self._link_text = []
        elif tag in {"h1", "h2", "h3", "h4"}:
            self._heading = tag
            self._buf = []
        elif tag == "address":
            self._address += 1

    def handle_endtag(self, tag):
        if tag in self._stack:
            while self._stack and self._stack.pop() != tag:
                pass
        if tag == "title" and self._capture == "title":
            self.title = _squash("".join(self._buf))
            self._capture = None
        elif tag == "style" and self._capture == "style":
            if self._style_ok:
                self.inline_css.append("".join(self._buf))
            self._capture = None
        elif tag == "script" and self._capture == "jsonld":
            self.jsonld.append("".join(self._buf))
            self._capture = None
        elif tag in {"h1", "h2", "h3", "h4"} and self._heading == tag:
            text = _squash("".join(self._buf))
            if text:
                self.headings.append((tag, text))
                self.lines.append(text)
            self._heading = None
        elif tag == "a":
            if self._link_href is not None:
                self.links.append((self._link_href, _squash(" ".join(self._link_text))))
            self._link_href = None
        elif tag == "address" and self._address:
            self._address -= 1

    def handle_data(self, data):
        if self._capture in {"title", "style", "jsonld"}:
            self._buf.append(data)
            return
        if any(tag in SKIP_TEXT for tag in self._stack):
            return
        text = _squash(data)
        if not text:
            return
        if self._heading:
            self._buf.append(data)
            return
        if self._link_href is not None:
            self._link_text.append(text)
        if self._address:
            self.address_text.append(text)
        if len(text) >= 3:
            self.lines.append(text)


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def parse_html(html: str) -> _Page:
    page = _Page()
    try:
        page.feed(html)
        page.close()
    except Exception as exc:  # HTML cassé : on garde ce qui a été lu.
        log.info("html partiel: %s", exc)
    return page


# ---------------------------------------------------------------- extraction

GENERIC_HEADINGS = {
    "contact", "contactez-nous", "menu", "accueil", "nous contacter", "à propos", "a propos", "navigation",
    "newsletter", "suivez-nous", "liens utiles", "mentions légales", "recherche", "partager", "réseaux sociaux",
    "horaires", "plan du site", "cookies", "commentaires", "formulaire de contact", "home", "about", "skip to content",
}
PRICE_RE = re.compile(
    r"(?:(?:CHF|Fr\.?|SFr\.?|€|EUR|\$|USD|₡|CRC)\s?\d[\d'’ .,]*\d|\d[\d'’ .,]*\d?\s?(?:CHF|Fr\.?\b|€|EUR|\$|₡|colones?|francs?)|\bdès\s+\d+\s?(?:CHF|Fr\.?|€|₡))",
    re.I,
)
PHONE_RE = re.compile(r"(?<!\d)(?:\+41|0041|0)\s?\d{2}[\s.]?\d{3}[\s.]?\d{2}[\s.]?\d{2}(?!\d)")
CRI_PHONE_RE = re.compile(r"(?<!\d)(?:\+506\s?)?\d{4}[\s-]?\d{4}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
CH_POSTAL_RE = re.compile(r"\b(\d{4})\s+([A-ZÀ-Ý][A-Za-zÀ-ÿ'’-]+(?:[ -][A-ZÀ-Ý][A-Za-zÀ-ÿ'’-]+){0,2})")
LINK_HINTS = (
    ("services", "prestations", "prestation", "produits", "produit", "nos-", "carte", "menu", "boutique", "tarifs", "tarif", "offres", "catalogue", "interventions"),
    ("a-propos", "apropos", "about", "qui-sommes", "notre-histoire", "equipe", "entreprise", "societe"),
    ("contact",),
)


def _json_ld_items(page: _Page) -> list[dict]:
    items: list[dict] = []

    def walk(node):
        if isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            items.append(node)
            for key in ("@graph", "mainEntity", "hasOfferCatalog", "itemListElement", "makesOffer", "offers"):
                if key in node:
                    walk(node[key])

    for raw in page.jsonld:
        try:
            walk(json.loads(raw.strip()))
        except Exception:
            continue
    return items


def _types(item: dict) -> set[str]:
    kind = item.get("@type")
    return {str(k).lower() for k in (kind if isinstance(kind, list) else [kind])} if kind else set()


def _ld_first(items: list[dict], kinds: set[str]) -> dict:
    for item in items:
        if _types(item) & kinds:
            return item
    return {}


def _clean_name(title: str, host: str) -> tuple[str, str]:
    parts = [p.strip() for p in re.split(r"\s[\|\u2013\u2014\-\u00b7•:]\s|\s\|\s|&#8211;", title or "") if p.strip()]
    if not parts:
        return "", ""
    root = host.split(".")[-2] if host.count(".") >= 1 else host
    token = re.sub(r"[^a-z0-9]", "", root.lower())
    best = next((p for p in parts if token and token[:5] in re.sub(r"[^a-z0-9]", "", p.lower())), parts[0])
    rest = next((p for p in parts if p != best), "")
    return best, rest


def _abs(base: str, value: str) -> str:
    value = (value or "").strip()
    if not value or value.startswith(("data:", "javascript:", "mailto:", "tel:", "#")):
        return ""
    joined = urljoin(base, value)
    return joined if joined.startswith(("http://", "https://")) else ""


def _hex(value: str) -> str:
    value = value.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        value = "#" + "".join(ch * 2 for ch in value[1:])
    return value if re.fullmatch(r"#[0-9a-f]{6}", value) else ""


def _rgb_tuple(value: str) -> tuple[int, int, int]:
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _is_neutral(value: str) -> bool:
    r, g, b = _rgb_tuple(value)
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return s < 0.18 or v < 0.12 or (v > 0.95 and s < 0.25)


def css_colors(css: str) -> tuple[list[str], list[str]]:
    """(couleurs nommées primary/accent/brand, couleurs fréquentes). Hors variables WordPress de base."""
    named: list[str] = []
    for name, val in re.findall(r"--([a-z0-9-]*?(?:primary|accent|brand|main|secondary|theme)[a-z0-9-]*)\s*:\s*([^;}]+)", css, flags=re.I):
        if name.startswith(("wp-", "wp--")):
            continue
        match = re.search(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", val)
        if match and _hex(match.group(0)):
            named.append(_hex(match.group(0)))
            continue
        hsl = re.search(r"(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)%[\s,]+(\d+(?:\.\d+)?)%", val)
        if hsl:
            hh, ss, ll = float(hsl.group(1)) / 360, float(hsl.group(2)) / 100, float(hsl.group(3)) / 100
            r, g, b = colorsys.hls_to_rgb(hh % 1, ll, ss)
            named.append("#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255)))
    counts: dict[str, int] = {}
    for raw in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", css):
        value = _hex(raw)
        if value and not _is_neutral(value):
            counts[value] = counts.get(value, 0) + 1
    frequent = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])]
    return named, frequent


def dominant_colors(data: bytes, count: int = 4) -> list[str]:
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img.thumbnail((160, 160))
        img = img.convert("RGBA")
    except Exception:
        return []
    pixels = [(r, g, b) for r, g, b, a in img.getdata() if a > 200]
    if not pixels:
        return []
    from PIL import Image as _I

    tmp = _I.new("RGB", (len(pixels), 1))
    tmp.putdata(pixels)
    pal = tmp.quantize(colors=8, method=_I.Quantize.MEDIANCUT)
    palette = pal.getpalette() or []
    counts = sorted(pal.getcolors() or [], reverse=True)
    result: list[tuple[float, str]] = []
    total = float(sum(c for c, _ in counts)) or 1.0
    for number, index in counts:
        r, g, b = palette[index * 3:index * 3 + 3]
        value = "#%02x%02x%02x" % (r, g, b)
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < 0.2 or v < 0.14:
            continue
        result.append(((number / total) * (0.4 + s), value))
    result.sort(reverse=True)
    out: list[str] = []
    for _, value in result:
        if all(_dist(value, other) > 60 for other in out):
            out.append(value)
    return out[:count]


def _dist(a: str, b: str) -> float:
    ra, rb = _rgb_tuple(a), _rgb_tuple(b)
    return sum((x - y) ** 2 for x, y in zip(ra, rb)) ** 0.5


def detect_tone(lines: list[str]) -> str:
    text = " ".join(lines[:200]).lower()
    if not text.strip():
        return ""
    vous = len(re.findall(r"\b(vous|votre|vos)\b", text))
    tu = len(re.findall(r"\b(tu|ton|ta|tes|toi)\b", text))
    traits = []
    if vous or tu:
        traits.append("tutoiement" if tu > vous else "vouvoiement")
    if re.search(r"urgence|24\s?h|7\s?j|rapide|dépann|intervention", text):
        traits.append("réactif et rassurant")
    if re.search(r"artisan|fait maison|fait main|traditionnel|recette|famille|passion", text):
        traits.append("chaleureux et artisanal")
    if re.search(r"professionnel|expert|qualité|certifi|expérience|garantie|spécialis", text):
        traits.append("professionnel et expert")
    if re.search(r"inspir|élégan|luxe|exclusi|raffin", text):
        traits.append("soigné et haut de gamme")
    if text.count("!") >= 3:
        traits.append("enthousiaste")
    return ", ".join(traits[:4])


def _digits(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("0041"):
        digits = "0" + digits[4:]
    elif digits.startswith("41") and len(digits) == 11:
        digits = "0" + digits[2:]
    return digits


def _fmt_phone(value: str) -> str:
    digits = _digits(value)
    if len(digits) == 10 and digits.startswith("0"):
        return f"{digits[0:3]} {digits[3:6]} {digits[6:8]} {digits[8:10]}"
    return _squash(value)


def _unique_phones(values: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for value in values:
        key = _digits(value)
        if key and key not in seen:
            seen[key] = _fmt_phone(value)
    return list(seen.values())


def _strip_contacts(text: str) -> str:
    """Retire les phrases qui ne sont que des numéros ou des noms de contact (« X, Directeur 079 … »)."""
    parts = re.split(r"(?<=[.!?])\s+", text or "")
    kept = [p for p in parts if not PHONE_RE.search(p)]
    cleaned = " ".join(kept) if kept else (PHONE_RE.split(text or "")[0] if text else "")
    return _squash(cleaned)


def _short(text: str, limit: int) -> str:
    text = _squash(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def _first_sentence(text: str, limit: int = 220) -> str:
    text = _squash(text)
    match = re.match(r"(.{20,}?[.!?])(\s|$)", text)
    return _short(match.group(1) if match else text, limit)


def pick_internal_links(page: _Page, base: str, limit: int = 2) -> list[str]:
    host = (urlparse(base).hostname or "").removeprefix("www.")
    scored: list[tuple[int, str]] = []
    seen = {base.rstrip("/")}
    for href, text in page.links:
        url = _abs(base, href)
        if not url:
            continue
        parsed = urlparse(url)
        if (parsed.hostname or "").removeprefix("www.") != host:
            continue
        clean = urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
        if clean.rstrip("/") in seen or re.search(r"\.(pdf|jpg|jpeg|png|gif|webp|zip|xml)$", parsed.path, re.I):
            continue
        hay = (parsed.path + " " + text).lower()
        for rank, hints in enumerate(LINK_HINTS):
            if any(h in hay for h in hints):
                scored.append((rank, clean))
                seen.add(clean.rstrip("/"))
                break
    scored.sort(key=lambda item: item[0])
    return [url for rank, url in scored if rank < 2][:limit]


def extract_page(html: str, url: str) -> dict:
    page = parse_html(html)
    host = (urlparse(url).hostname or "").removeprefix("www.")
    items = _json_ld_items(page)
    org = _ld_first(items, {"organization", "localbusiness", "store", "restaurant", "bakery", "plumber", "homeandconstructionbusiness", "foodestablishment", "professionalservice", "website"})
    meta = page.meta
    title_name, title_rest = _clean_name(page.title, host)
    name = _squash(str(org.get("name") or meta.get("og:site_name") or meta.get("application-name") or title_name or host))
    name_head, name_tail = _clean_name(name, host)
    if name_head and name_tail:
        name, title_rest = name_head, title_rest or name_tail
    description = _squash(str(meta.get("description") or meta.get("og:description") or org.get("description") or meta.get("twitter:description") or ""))
    description = _strip_contacts(description)
    h1 = next((t for tag, t in page.headings if tag == "h1"), "")
    tagline = ""
    for candidate in (title_rest, h1):
        if candidate and candidate.lower() != name.lower() and 4 <= len(candidate) <= 140:
            tagline = candidate
            break

    prices: list[str] = []
    for line in page.lines:
        if len(line) <= 140 and PRICE_RE.search(line) and line not in prices:
            prices.append(line)
    for item in items:
        offer_price = item.get("price")
        if offer_price and item.get("name"):
            label = f"{item['name']} : {offer_price} {item.get('priceCurrency', '')}".strip()
            if label not in prices:
                prices.append(label)
        if item.get("priceRange"):
            prices.append(f"Gamme de prix : {item['priceRange']}")

    offerings: list[str] = []
    for tag, text in page.headings:
        low = text.lower().strip(" :!")
        if tag in {"h2", "h3", "h4"} and 3 <= len(text) <= 70 and not text.endswith("?") and low not in GENERIC_HEADINGS and text not in offerings:
            offerings.append(text)
    for item in items:
        if item.get("name") and _types(item) & {"service", "product", "offer", "menuitem"} and item["name"] not in offerings:
            offerings.append(_squash(str(item["name"])))

    emails = [m.lower() for m in EMAIL_RE.findall(" ".join(page.lines)) if not m.lower().endswith(("png", "jpg", "webp"))]
    for href, _t in page.links:
        if href.startswith("mailto:"):
            emails.append(href[7:].split("?")[0].lower())
    phones: list[str] = []
    for href, _t in page.links:
        if href.startswith("tel:"):
            phones.append(_squash(href[4:]))
    blob = " ".join(page.lines) + " " + str(meta.get("description") or "")
    phones += [_squash(p) for p in PHONE_RE.findall(blob)]
    phones = _unique_phones(phones)
    if org.get("telephone"):
        phones.insert(0, _squash(str(org["telephone"])))

    address = org.get("address")
    street = city = region = postal = ""
    if isinstance(address, dict):
        street = _squash(str(address.get("streetAddress") or ""))
        city = _squash(str(address.get("addressLocality") or ""))
        region = _squash(str(address.get("addressRegion") or address.get("addressCountry") or ""))
        postal = _squash(str(address.get("postalCode") or ""))
    elif isinstance(address, str):
        street = _squash(address)
    if not city:
        for chunk in page.address_text + page.lines[-60:]:
            match = CH_POSTAL_RE.search(chunk)
            if match:
                postal, city = match.group(1), match.group(2)
                break
    area = ""
    for source in (title_rest, description):
        match = re.search(r"(?:toute la |dans toute la |en )?(suisse romande|romandie|canton de [A-ZÀ-Ý][\w-]+|vaud|valais|genève|fribourg|neuchâtel|jura)", source or "", re.I)
        if match:
            area = match.group(0).strip()
            break

    icons = sorted(page.icons, key=lambda it: -int(re.match(r"(\d+)", it[1]).group(1)) if re.match(r"(\d+)", it[1] or "") else 0)
    logo = _abs(url, str(org.get("logo", {}).get("url") if isinstance(org.get("logo"), dict) else org.get("logo") or ""))
    if not logo:
        for img in page.images:
            hay = (img["src"] + " " + img["alt"] + " " + img["cls"] + " " + img["id"]).lower()
            if "logo" in hay and not img["src"].startswith("data:"):
                logo = _abs(url, img["src"])
                break
    if not logo and icons:
        logo = _abs(url, icons[0][0])
    og_image = _abs(url, meta.get("og:image", "") or meta.get("twitter:image", ""))

    images: list[str] = []
    for candidate in [og_image] + [_abs(url, i["src"]) for i in page.images]:
        if not candidate or candidate == logo or candidate in images:
            continue
        low = candidate.lower()
        if low.endswith((".svg", ".gif", ".ico")) or any(w in low for w in ("logo", "icon", "sprite", "pixel", "avatar", "emoji", "placeholder")):
            continue
        images.append(candidate)
    images = images[:8]

    named: list[str] = []
    frequent: list[str] = []
    for css in page.inline_css:
        a, b = css_colors(css)
        named += a
        frequent += b
    theme = _hex(meta.get("theme-color", "")) or _hex(meta.get("msapplication-tilecolor", ""))
    lines = [line for line in page.lines if len(line) > 2]
    text_chars = sum(len(line) for line in lines)
    return {
        "name": name, "tagline": tagline, "description": description, "h1": h1,
        "offerings": offerings[:10], "prices": prices[:10], "emails": list(dict.fromkeys(emails))[:2],
        "phones": list(dict.fromkeys(phones))[:3], "street": street, "city": city, "postal": postal, "region": region or area,
        "area": area, "logo": logo, "og_image": og_image, "images": images, "theme_color": theme,
        "named_colors": named[:6], "frequent_colors": frequent[:8], "stylesheets": [_abs(url, s) for s in page.stylesheets if _abs(url, s)],
        "lines": lines[:120], "text_chars": text_chars, "lang": page.lang, "spa": text_chars < 250 and bool(page.scripts),
        "_page": page,
    }


async def _fetch_text(client, url: str, max_bytes: int) -> tuple[str, int, str]:
    final, status, ctype, body = await safe_get(client, url, max_bytes, "text/html,application/xhtml+xml,text/css;q=0.9,*/*;q=0.5")
    charset = "utf-8"
    match = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    if match:
        charset = match.group(1)
    try:
        text = body.decode(charset, "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    return text, status, final


def palette_from_brand(colors: list[str]) -> dict:
    """Palette vidéo à partir des couleurs de marque : fond sombre teinté, accents de marque."""
    accents = [c for c in colors if c and not _is_neutral(c)] or [c for c in colors if c]
    if not accents:
        return {}
    main = accents[0]
    second = next((c for c in accents[1:] if _dist(c, main) > 70), None)
    r, g, b = _rgb_tuple(main)
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)

    def mix(hh, ss, vv):
        rr, gg, bb = colorsys.hsv_to_rgb(hh, ss, vv)
        return "#%02x%02x%02x" % (round(rr * 255), round(gg * 255), round(bb * 255))

    accent = main if v >= 0.45 else mix(h, max(0.5, s), 0.85)
    light = None
    if second:
        sr, sg, sb = _rgb_tuple(second)
        sv = colorsys.rgb_to_hsv(sr / 255, sg / 255, sb / 255)[2]
        light = second if sv >= 0.6 else None
    accent2 = light or mix(h, 0.22, 0.97)
    return {
        "bg": mix(h, min(0.75, s + 0.1), 0.09), "mid": mix(h, min(0.7, s), 0.26),
        "accent": accent, "accent2": accent2, "ink": "#f8f6f2", "gold": accent2,
    }


async def build_brand(raw_url: str, on_status=None, with_images: bool = True) -> dict:
    """Lit le site et renvoie la fiche entreprise. Lève UnsafeURL si l'adresse est interdite."""
    url = await assert_public(raw_url)
    host = (urlparse(url).hostname or "").removeprefix("www.")
    brand: dict = {"url": url, "host": host, "ok": False, "notes": [], "sources": []}

    async def say(text: str) -> None:
        if on_status:
            await on_status(text)

    async with make_client() as client:
        try:
            html, status, final = await _fetch_text(client, url, MAX_HTML)
        except UnsafeURL:
            raise
        except Exception as exc:
            brand["notes"].append(f"Lecture du site impossible ({type(exc).__name__}: {str(exc)[:120]}).")
            return brand
        if status >= 400 or not re.search(r"<html|<head|<body", html, re.I):
            brand["notes"].append(f"Le site répond HTTP {status} : page inutilisable pour une fiche de marque.")
            return brand
        base = extract_page(html, final)
        brand["sources"].append(final)
        pages = [base]
        await say(f"Page d'accueil lue : {final}")
        for link in pick_internal_links(base["_page"], final):
            try:
                sub_html, sub_status, sub_final = await _fetch_text(client, link, MAX_HTML)
            except Exception as exc:
                log.info("page %s ignorée: %s", link, exc)
                continue
            if sub_status < 400:
                pages.append(extract_page(sub_html, sub_final))
                brand["sources"].append(sub_final)
                await say(f"Page lue : {sub_final}")
        brand.update(_merge(pages, final))

        css_named, css_freq = list(base["named_colors"]), list(base["frequent_colors"])
        for sheet in base["stylesheets"][:3]:
            low = sheet.lower()
            if any(skip in low for skip in ("wp-includes", "/plugins/", "fonts.googleapis", "gutenberg")):
                continue
            try:
                css, css_status, _ = await _fetch_text(client, sheet, MAX_CSS)
            except Exception:
                continue
            if css_status < 400:
                a, b = css_colors(css)
                css_named += a
                css_freq += b
        logo_colors: list[str] = []
        if with_images:
            for candidate in [brand.get("logo"), brand.get("og_image")]:
                if not candidate or logo_colors:
                    continue
                try:
                    _f, st, ctype, data = await safe_get(client, candidate, MAX_IMAGE, "image/*")
                except Exception:
                    continue
                if st < 400 and "svg" not in (ctype or "") and data:
                    logo_colors = dominant_colors(data)
        ordered: list[str] = []
        primary = [brand.get("theme_color")] + logo_colors
        for group in (primary, css_named if len([c for c in primary if c]) < 2 else [], css_freq if len([c for c in primary if c]) < 2 else []):
            for value in group:
                if value and value not in ordered and all(_dist(value, o) > 40 for o in ordered):
                    ordered.append(value)
        brand["colors"] = ordered[:4]
        brand["logo_colors"] = logo_colors
    brand["ok"] = bool(brand.get("name"))
    if brand.get("spa"):
        brand["notes"].append("Le site affiche son contenu par JavaScript : peu de texte lisible sans navigateur.")
    brand["tone"] = detect_tone(brand.pop("lines", []))
    return brand


def _merge(pages: list[dict], url: str) -> dict:
    first = pages[0]
    out = {
        k: first.get(k, "") for k in (
            "name", "tagline", "description", "logo", "og_image", "theme_color", "city", "postal", "street", "region", "area", "lang",
        )
    }
    out["offerings"], out["prices"], out["phones"], out["emails"], out["images"], out["lines"] = [], [], [], [], [], []
    for page in pages:
        for key in ("offerings", "prices", "phones", "emails", "images", "lines"):
            for value in page.get(key) or []:
                if value not in out[key]:
                    out[key].append(value)
        for key in ("city", "postal", "street", "region", "area", "description", "logo"):
            if not out.get(key) and page.get(key):
                out[key] = page[key]
    out["offerings"] = out["offerings"][:10]
    out["prices"] = out["prices"][:10]
    out["images"] = out["images"][:8]
    out["text_chars"] = sum(p.get("text_chars", 0) for p in pages)
    out["spa"] = all(p.get("spa") for p in pages)
    place = ", ".join(x for x in [(out.get("postal") + " " + out.get("city")).strip(), out.get("region") or ""] if x)
    out["location"] = place or out.get("area", "")
    return out


# ---------------------------------------------------------------- repli Grok, résumé, intégration

async def grok_brand_search(raw_url: str, host: str, base_url: str, api_key: str, model: str, post=None) -> dict:
    """Repli : demande à Grok (web_search) les faits publics sur l'entreprise. Retourne {} si rien de sûr."""
    prompt = (
        f"Trouve ce qui est publiquement vérifiable sur l'entreprise dont le site est {raw_url} (domaine {host}). "
        "Utilise la recherche web. Réponds par un seul objet JSON, sans markdown : "
        '{"name":"","tagline":"","description":"","offerings":[""],"prices":[""],"city":"","region":"","phone":"","tone":"","colors":["#rrggbb"],"found":true}. '
        "Ne mets que des faits trouvés ; laisse vide ce qui est inconnu. Aucun prix ni adresse inventés. "
        'Si tu ne trouves aucune entreprise correspondante, renvoie {"found":false}.'
    )
    payload = {"model": model, "input": [{"role": "user", "content": prompt}], "tools": [{"type": "web_search"}]}
    if post is None:
        async def post(url, body):
            async with httpx.AsyncClient(timeout=120) as client:
                response = await client.post(url, headers={"Authorization": f"Bearer {api_key}"}, json=body)
            if response.status_code >= 300:
                raise RuntimeError(f"HTTP {response.status_code} {response.text[:200]}")
            return response.json()
    data = await post(f"{base_url}/responses", payload)
    texts = []
    if data.get("output_text"):
        texts.append(str(data["output_text"]))
    for item in data.get("output") or []:
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("text"):
                texts.append(str(content["text"]))
    text = "\n".join(texts)
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return {}
    try:
        found = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(found, dict) or found.get("found") is False:
        return {}
    return found


def merge_search(brand: dict, found: dict) -> dict:
    """Complète la fiche avec les faits de la recherche web, sans écraser ce que le site a donné."""
    if not found:
        return brand
    brand["from_search"] = True
    for key in ("name", "tagline", "description", "tone", "region"):
        if not brand.get(key) and found.get(key):
            brand[key] = _squash(str(found[key]))
    if not brand.get("city") and found.get("city"):
        brand["city"] = _squash(str(found["city"]))
    for key in ("offerings", "prices"):
        merged = list(brand.get(key) or [])
        for value in found.get(key) or []:
            value = _squash(str(value))
            if value and value not in merged:
                merged.append(value)
        brand[key] = merged[:10]
    if found.get("phone") and not brand.get("phones"):
        brand["phones"] = [_squash(str(found["phone"]))]
    colors = [c for c in (_hex(str(v)) for v in found.get("colors") or []) if c]
    if colors and not brand.get("colors"):
        brand["colors"] = colors[:4]
    brand["location"] = ", ".join(x for x in [brand.get("city") or "", brand.get("region") or ""] if x) or brand.get("location", "")
    brand["ok"] = bool(brand.get("name"))
    brand["sources"] = list(brand.get("sources") or []) + ["recherche web (Grok)"]
    return brand


def brand_summary(brand: dict) -> str:
    """Résumé lisible : sert au panneau de réflexion et au prompt du script."""
    if not brand.get("ok"):
        return ""
    lines = [f"Entreprise : {brand['name']}" + (f" — {brand['tagline']}" if brand.get("tagline") else "")]
    if brand.get("description"):
        lines.append("Activité : " + _short(brand["description"], 300))
    if brand.get("offerings"):
        lines.append("Produits / services visibles : " + " ; ".join(_short(o, 60) for o in brand["offerings"][:8]))
    if brand.get("prices"):
        lines.append("Prix affichés sur le site : " + " ; ".join(_short(p, 90) for p in brand["prices"][:6]))
    else:
        lines.append("Prix : aucun prix visible sur le site, n'en annonce aucun.")
    if brand.get("location"):
        lines.append("Lieu : " + brand["location"] + (f" ({brand['street']})" if brand.get("street") else ""))
    contact = [*brand.get("phones", [])[:2], *brand.get("emails", [])[:1]]
    if contact:
        lines.append("Contact : " + ", ".join(contact))
    if brand.get("tone"):
        lines.append("Ton du site : " + brand["tone"])
    if brand.get("colors"):
        lines.append("Couleurs de marque : " + ", ".join(brand["colors"][:4]))
    lines.append("Site : " + brand["url"])
    if brand.get("notes"):
        lines.append("Limites : " + " ".join(brand["notes"]))
    return "\n".join(lines)


def hashtag_word(value: str) -> str:
    import unicodedata

    folded = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]", "", folded)[:28]


def apply_brand_to_plan(plan: dict, brand: dict) -> dict:
    """Légende et hashtags avec le nom et le lieu ; palette de marque ; carte finale."""
    if not brand.get("ok"):
        return plan
    name = brand["name"]
    caption = str(plan.get("caption") or "").strip()
    if name.lower() not in caption.lower():
        caption = f"{name} — {caption}" if caption else name
    place = brand.get("city") or brand.get("area") or ""
    if place and place.lower() not in caption.lower():
        caption = f"{caption} 📍 {place}"
    plan["caption"] = caption.strip()
    tags = [h for h in (plan.get("hashtags") or [])]
    wanted = []
    word = hashtag_word(name)
    if word:
        wanted.append("#" + word.lower())
    for geo in (brand.get("city"), brand.get("area"), brand.get("region")):
        token = hashtag_word(geo or "")
        if token:
            wanted.append("#" + token.lower())
    merged: list[str] = []
    for tag in wanted + tags:
        if tag.lower() not in {m.lower() for m in merged}:
            merged.append(tag)
    plan["hashtags"] = merged[:8]
    universe = plan.setdefault("universe", {})
    palette = palette_from_brand(brand.get("colors") or [])
    if palette:
        universe["palette"] = {**(universe.get("palette") or {}), **palette}
        universe["name"] = f"Marque {name}"
    universe["motif"] = "product"
    return plan


async def download_assets(brand: dict, dest: Path, limit: int = 3) -> dict:
    """Télécharge le logo et quelques images du site (taille plafonnée) pour le rendu. Retourne les chemins."""
    from PIL import Image

    dest.mkdir(parents=True, exist_ok=True)
    result: dict = {"logo": "", "images": []}
    async with make_client() as client:
        async def grab(url: str, name: str, max_side: int) -> str:
            try:
                _f, status, ctype, data = await safe_get(client, url, MAX_IMAGE, "image/png,image/jpeg,image/webp,image/*;q=0.8")
            except Exception as exc:
                log.info("image %s ignorée: %s", url, exc)
                return ""
            if status >= 400 or not data or "svg" in (ctype or "").lower():
                return ""
            try:
                img = Image.open(io.BytesIO(data))
                img.load()
                if min(img.size) < 64:
                    return ""
                img.thumbnail((max_side, max_side))
                has_alpha = img.mode in {"RGBA", "LA", "P"}
                path = dest / (name + (".png" if has_alpha else ".jpg"))
                (img.convert("RGBA") if has_alpha else img.convert("RGB")).save(path)
                return str(path)
            except Exception as exc:
                log.info("image %s illisible: %s", url, exc)
                return ""

        if brand.get("logo"):
            result["logo"] = await grab(brand["logo"], "logo", 700)
        for index, url in enumerate(brand.get("images") or []):
            if len(result["images"]) >= limit:
                break
            path = await grab(url, f"image_{index}", 1600)
            if path:
                result["images"].append(path)
    return result
