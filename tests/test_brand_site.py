import asyncio
import io

import httpx
import pytest

import app.brand as brand_mod
from app.brand import (
    UnsafeURL,
    apply_brand_to_plan,
    assert_public,
    brand_summary,
    dominant_colors,
    extract_page,
    grok_brand_search,
    ip_is_public,
    merge_search,
    normalize_url,
    palette_from_brand,
    safe_get,
)

WORDPRESS_HTML = """<!doctype html><html lang="fr-FR"><head>
<title>Boulangerie Dupont &#8211; Pain artisanal à Lausanne</title>
<meta name="description" content="Pain au levain et viennoiseries faits maison. Appelez le 021 555 12 34. Nous sommes ouverts 7 j/7.">
<meta name="theme-color" content="#c0392b">
<meta property="og:image" content="/img/hero.jpg">
<link rel="icon" href="/favicon.png" sizes="64x64">
<style id="wp-block-library-inline-css">:root{--wp-admin-theme-color:#3858e9;--wp--preset--color--vivid-red:#cf2e2e}</style>
<style>:root{--primary:#c0392b;--accent:#f1c40f}</style>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Bakery","name":"Boulangerie Dupont",
"telephone":"+41215551234","address":{"@type":"PostalAddress","streetAddress":"Rue du Pain 3","postalCode":"1003","addressLocality":"Lausanne"},"priceRange":"CHF 3-12"}</script>
</head><body><header><img src="/logo.png" alt="Logo Dupont" class="logo"></header>
<h1>Le pain comme avant</h1>
<h2>Nos produits</h2><h2>Tresse au beurre</h2><h3>Pain au levain</h3><h2>Contact</h2><h2>Où nous trouver ?</h2>
<p>Baguette tradition : 1.80 CHF</p><p>Tresse 4.50 CHF pièce</p>
<p>Vous pouvez commander par mail : info@dupont.ch</p>
<a href="/a-propos">À propos</a><a href="/nos-produits">Nos produits</a><a href="https://autre.com/x">dehors</a>
<img src="/img/pain.jpg" alt="pain" width="800"><img src="/img/icon-small.png" alt="icon">
</body></html>"""


def _public(monkeypatch, address="93.184.216.34"):
    async def fake(host):
        return [address]

    monkeypatch.setattr(brand_mod, "resolve_host", fake)


def test_ip_guard():
    for bad in ("127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.1", "169.254.169.254", "0.0.0.0", "::1", "fc00::1", "fe80::1",
                "::ffff:127.0.0.1", "100.64.0.1", "198.18.0.5", "224.0.0.1"):
        assert not ip_is_public(bad), bad
    assert ip_is_public("93.184.216.34") and ip_is_public("2606:4700:4700::1111")


@pytest.mark.parametrize("raw", [
    "file:///etc/passwd", "ftp://example.com", "javascript:alert(1)", "http://localhost/", "http://127.0.0.1/", "http://[::1]/",
    "http://169.254.169.254/latest/meta-data", "http://user:pw@example.com/", "https://example.com:22/", "http://intranet",
    "http://service.internal/", "http://10.0.0.5/", "http://2130706433/", "", "   ",
])
def test_normalize_refuses_dangerous_urls(raw):
    with pytest.raises(UnsafeURL):
        normalize_url(raw)


def test_normalize_accepts_and_cleans():
    assert normalize_url("annareposteria.com") == "https://annareposteria.com/"
    assert normalize_url("  HTTPS://WWW.Exemple.CH/Pages?x=1#frag ") == "https://www.exemple.ch/Pages?x=1"


def test_dns_pointing_to_private_is_refused(monkeypatch):
    _public(monkeypatch, "10.0.0.7")
    with pytest.raises(UnsafeURL):
        asyncio.run(assert_public("https://innocent.example.com"))

    async def mixed(host):
        return ["93.184.216.34", "127.0.0.1"]

    monkeypatch.setattr(brand_mod, "resolve_host", mixed)
    with pytest.raises(UnsafeURL):
        asyncio.run(assert_public("https://innocent.example.com"))


def test_redirect_to_internal_address_is_blocked(monkeypatch):
    _public(monkeypatch)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, text="secret")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await safe_get(client, "https://example.com/", 1000)

    with pytest.raises(UnsafeURL):
        asyncio.run(run())
    assert seen == ["https://example.com/"]


def test_redirect_loop_size_cap_and_user_agent(monkeypatch):
    _public(monkeypatch)
    agents = []

    def handler(request: httpx.Request) -> httpx.Response:
        agents.append(request.headers["user-agent"])
        if request.url.path == "/start":
            return httpx.Response(301, headers={"location": "/final"})
        if request.url.path == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        return httpx.Response(200, content=b"x" * 5000, headers={"content-type": "text/html"})

    async def run(path, cap=3000):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await safe_get(client, "https://example.com" + path, cap)

    final, status, _ctype, body = asyncio.run(run("/start"))
    assert final.endswith("/final") and status == 200 and len(body) == 3000
    with pytest.raises(brand_mod.FetchError):
        asyncio.run(run("/start", cap=1000))
    assert all(agent.startswith("MedIA/") for agent in agents)
    assert agents[0].isascii()
    with pytest.raises(Exception):
        asyncio.run(run("/loop"))


def test_extract_wordpress_like_page():
    info = extract_page(WORDPRESS_HTML, "https://dupont.ch/")
    assert info["name"] == "Boulangerie Dupont"
    assert info["city"] == "Lausanne" and info["postal"] == "1003"
    assert info["phones"][0].replace(" ", "").endswith("215551234") or "021 555 12 34" in info["phones"]
    assert "info@dupont.ch" in info["emails"]
    assert "Tresse au beurre" in info["offerings"] and "Pain au levain" in info["offerings"]
    assert "Contact" not in info["offerings"] and not any(o.endswith("?") for o in info["offerings"])
    assert any("1.80 CHF" in price for price in info["prices"])
    assert info["theme_color"] == "#c0392b"
    assert "#c0392b" in info["named_colors"]
    assert "#3858e9" not in info["named_colors"] + info["frequent_colors"] and "#cf2e2e" not in info["frequent_colors"]
    assert info["logo"] == "https://dupont.ch/logo.png"
    assert "https://dupont.ch/img/hero.jpg" in info["images"] and "https://dupont.ch/img/pain.jpg" in info["images"]
    assert not any("icon" in image for image in info["images"])
    assert "021 555 12 34" not in info["description"]
    assert not info["spa"]


def test_internal_links_same_host_only():
    from app.brand import pick_internal_links, parse_html

    page = parse_html(WORDPRESS_HTML)
    links = brand_mod.pick_internal_links(page, "https://dupont.ch/")
    assert links and all(link.startswith("https://dupont.ch/") for link in links)
    assert links[0].endswith("/nos-produits")


def test_spa_shell_is_flagged_and_prices_never_invented():
    html = '<html><head><title>App</title></head><body><div id="root"></div><script src="/assets/index.js"></script></body></html>'
    info = extract_page(html, "https://spa.example/")
    assert info["spa"] and info["prices"] == []
    summary = brand_summary({"ok": True, "name": "X", "url": "https://spa.example/", "prices": [], "notes": ["JS"]})
    assert "aucun prix visible" in summary


def test_dominant_colors_and_palette():
    from PIL import Image

    img = Image.new("RGB", (80, 80), (210, 178, 103))
    for x in range(40):
        for y in range(80):
            img.putpixel((x, y), (30, 60, 160))
    buffer = io.BytesIO()
    img.save(buffer, "PNG")
    colors = dominant_colors(buffer.getvalue())
    assert len(colors) >= 2
    palette = palette_from_brand(colors)
    assert palette["accent"] and palette["bg"].startswith("#") and palette["ink"] == "#f8f6f2"
    assert palette_from_brand([]) == {}


def test_plan_gets_name_place_and_brand_palette():
    brand = {"ok": True, "name": "Boulangerie Dupont", "city": "Lausanne", "area": "", "region": "", "colors": ["#c0392b", "#f1c40f"], "host": "dupont.ch"}
    plan = {"caption": "Du pain qui sent bon.", "hashtags": ["#fyp"], "universe": {"palette": {"bg": "#000000"}}}
    out = apply_brand_to_plan(plan, brand)
    assert "Boulangerie Dupont" in out["caption"] and "Lausanne" in out["caption"]
    assert out["hashtags"][:2] == ["#boulangeriedupont", "#lausanne"]
    assert out["universe"]["palette"]["accent"] == "#c0392b" and out["universe"]["motif"] == "product"


def test_demo_script_uses_only_site_facts_and_ends_on_name_and_site():
    from app.planner import demo_plan

    brand = {"ok": True, "name": "Boulangerie Dupont", "host": "dupont.ch", "tagline": "Pain artisanal", "description": "",
             "offerings": ["Tresse au beurre"], "location": "1003 Lausanne", "colors": ["#c0392b"], "city": "Lausanne"}
    plan = demo_plan("Présenter Boulangerie Dupont", "entreprise", "entreprise", "", None, brand)
    texts = [s["display_text"] for s in plan["sentences"]]
    assert texts[0].endswith("?") and "Boulangerie Dupont" in texts[0]
    assert "dupont.ch" in texts[-1] and "dupont point ch" in plan["sentences"][-1]["tts_text"]
    assert not any(ch.isdigit() for text in texts[:-1] for ch in text.replace("1003", ""))
    assert "Lausanne" in plan["caption"]


def test_grok_fallback_parses_and_merge_keeps_site_facts():
    captured = {}

    async def post(url, body):
        captured["tools"] = body["tools"]
        return {"output": [{"content": [{"text": 'Voici : {"name":"Anna","description":"Pâtisserie artisanale","offerings":["Gâteaux"],"city":"San Miguel","colors":["#aa3366"],"found":true}'}]}]}

    found = asyncio.run(grok_brand_search("https://x.example", "x.example", "https://api.x.ai/v1", "k", "m", post=post))
    assert captured["tools"] == [{"type": "web_search"}]
    base = {"ok": False, "name": "", "offerings": ["Pain"], "notes": []}
    merged = merge_search(base, found)
    assert merged["ok"] and merged["name"] == "Anna" and merged["offerings"] == ["Pain", "Gâteaux"] and merged["from_search"]
    keep = merge_search({"ok": True, "name": "Site", "description": "Mon texte"}, found)
    assert keep["name"] == "Site" and keep["description"] == "Mon texte"

    async def none(url, body):
        return {"output_text": '{"found": false}'}

    assert asyncio.run(grok_brand_search("https://x.example", "x.example", "u", "k", "m", post=none)) == {}


def test_brand_frames_use_palette_logo_and_end_card(tmp_path):
    from PIL import Image
    from app.render import engine
    from app.timeline import build_shots, sentence_spans

    Image.new("RGB", (900, 1400), (200, 60, 40)).save(tmp_path / "photo.jpg")
    Image.new("RGBA", (400, 200), (240, 200, 20, 255)).save(tmp_path / "logo.png")
    sentences = [{"display_text": "Une question ?", "tts_text": "Une question ?"}, {"display_text": "Retrouvez Dupont sur dupont.ch.", "tts_text": "x"}]
    duration = 12.0
    spans = sentence_spans(sentences, duration)
    spec = {
        "style": "entreprise", "duration": duration,
        "universe": {"motif": "product", "palette": palette_from_brand(["#c0392b", "#f1c40f"])},
        "shots": build_shots(duration, spans, "entreprise"), "spans": spans,
        "brand": {"name": "Dupont", "host": "dupont.ch", "location": "Lausanne", "logo": str(tmp_path / "logo.png"), "images": [str(tmp_path / "photo.jpg")]},
    }
    early = engine.render_frame(spec, 1.0)
    end = engine.render_frame(spec, duration - 0.5)
    assert early.size == end.size == (1080, 1920)
    assert early.getpixel((540, 1000))[0] > early.getpixel((540, 1000))[2]
    assert end.getpixel((540, 640)) != early.getpixel((540, 640))
    assert end.getpixel((540, 640))[0] > 200
    spec["brand"]["images"] = []
    spec["brand"]["logo"] = ""
    spec.pop("_cache")
    assert engine.render_frame(spec, 5.0).size == (1080, 1920)


def test_job_rejects_internal_link_and_empty_entreprise(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    from app.auth import COOKIE, make_session

    client = TestClient(main.app)
    client.cookies.set(COOKIE, make_session())
    bad = client.post("/api/jobs", data={"agent": "entreprise", "style": "entreprise", "subject": "", "company_url": "http://169.254.169.254/"})
    assert bad.status_code == 400 and "refusé" in bad.json()["detail"]
    empty = client.post("/api/jobs", data={"agent": "entreprise", "style": "entreprise", "subject": ""})
    assert empty.status_code == 400
    private = client.post("/api/jobs", data={"agent": "entreprise", "style": "entreprise", "subject": "Pub", "company_url": "http://localhost:8080"})
    assert private.status_code == 400


def test_studio_page_has_company_field():
    from fastapi.testclient import TestClient
    import app.main as main

    html = TestClient(main.app).get("/studio").text
    assert 'id="company-url"' in html and "Lien de l'entreprise" in html
