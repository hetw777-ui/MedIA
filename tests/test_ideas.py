import json

from fastapi.testclient import TestClient

from app.config import app_password
from app.ideas import LONG, SHORT, UNVERIFIED, clear_cache, normalize_duration
from app.main import app


def auth_client():
    client = TestClient(app)
    response = client.post("/api/login", json={"password": app_password()})
    assert response.status_code == 200
    return client


def _rows(count=6, url=None):
    return {
        "ideas": [
            {
                "title": f"Titre {index}",
                "hook": f"Tu savais ça, numéro {index} ?",
                "why": "Parce que le sujet tourne aujourd'hui.",
                "source_url": url if index == 0 else None,
                "duration": "61-65" if index % 2 else "35-45",
                "subject": f"Tu savais ça, numéro {index} ?",
            }
            for index in range(count)
        ]
    }


class _Response:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _install(monkeypatch, handler):
    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            return handler(url, json)

    monkeypatch.setattr("app.ideas.httpx.AsyncClient", Client)


def test_duration_buckets():
    assert normalize_duration("35-45") == SHORT
    assert normalize_duration("40") == SHORT
    assert normalize_duration(63) == LONG
    assert normalize_duration("une minute") == LONG
    assert normalize_duration("") == SHORT


def test_ideas_require_auth():
    client = TestClient(app)
    assert client.get("/api/ideas?agent=videos").status_code == 401
    page = client.get("/studio")
    assert page.status_code == 200
    assert 'id="ideas-btn"' in page.text and ">Idées<" in page.text
    script = client.get("/static/app.js").text
    assert "/api/ideas?" in script and 'subject").value' in script


def test_demo_ideas_for_each_agent(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    clear_cache()
    client = auth_client()
    for agent in ("videos", "music", "entreprise"):
        response = client.get(f"/api/ideas?agent={agent}")
        assert response.status_code == 200
        data = response.json()
        assert data["source"] == "demo"
        assert data["label"] == "Exemples de démo"
        assert data["verified"] is False
        assert data["cached"] is False
        assert 6 <= len(data["ideas"]) <= 8
        durations = {item["duration"] for item in data["ideas"]}
        assert durations <= {SHORT, LONG}
        assert SHORT in durations and LONG in durations
        for item in data["ideas"]:
            assert item["title"] and item["hook"] and item["why"] and item["subject"]
            assert item["source_url"] is None
    again = client.get("/api/ideas?agent=videos")
    assert again.json()["cached"] is True
    refreshed = client.get("/api/ideas?agent=videos&refresh=1")
    assert refreshed.json()["cached"] is False
    assert client.get("/api/ideas?agent=autre").status_code == 400


def test_cache_expires(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    clear_cache()
    client = auth_client()
    assert client.get("/api/ideas?agent=music").json()["cached"] is False
    import app.ideas as ideas

    ideas._cache["music"]["at"] -= ideas.TTL_S + 5
    assert client.get("/api/ideas?agent=music").json()["cached"] is False


def test_xai_search_is_preferred(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.x.ai/v1")
    monkeypatch.setenv("LLM_MODEL", "grok-4.7")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    clear_cache()
    body = _rows(url="https://www.youtube.com/watch?v=abc")
    calls = []

    def handler(url, payload):
        calls.append(url)
        assert payload["tools"][0]["type"] == "web_search"
        assert payload["tools"][1]["type"] == "x_search"
        assert "from_date" in payload["tools"][1] and "to_date" in payload["tools"][1]
        return _Response(200, {
            "output_text": json.dumps(body),
            "output": [{
                "type": "web_search_call",
                "action": {"sources": [{"url": "https://www.youtube.com/watch?v=abc", "title": "YT"}]},
            }],
        })

    _install(monkeypatch, handler)
    data = auth_client().get("/api/ideas?agent=videos").json()
    assert calls == ["https://api.x.ai/v1/responses"]
    assert data["source"] == "xai" and data["verified"] is True
    assert data["label"] == "Tendances du jour"
    assert len(data["ideas"]) == 6
    assert data["ideas"][0]["source_url"] == "https://www.youtube.com/watch?v=abc"
    assert data["ideas"][0]["source_name"] == "YouTube"
    assert {item["duration"] for item in data["ideas"]} == {SHORT, LONG}


def test_tavily_fallback_keeps_only_known_links(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.x.ai/v1")
    monkeypatch.setenv("TAVILY_API_KEY", "tav-key")
    clear_cache()
    calls = []

    async def hits(query, max_results=6):
        calls.append(query)
        return [{"title": "BBC", "url": "https://www.bbc.com/news/story", "content": "Un sujet tech tourne."}]

    def handler(url, payload):
        calls.append(url)
        if url.endswith("/responses"):
            return _Response(503, {"error": "nope"})
        return _Response(200, {"choices": [{"message": {"content": json.dumps(_rows(url="https://evil.example/phish"))}}]})

    monkeypatch.setattr("app.ideas.tavily_hits", hits)
    _install(monkeypatch, handler)
    data = auth_client().get("/api/ideas?agent=entreprise").json()
    assert data["source"] == "tavily" and data["verified"] is True
    assert data["ideas"][0]["source_url"] == "https://www.bbc.com/news/story"
    assert all(item["source_url"] in {None, "https://www.bbc.com/news/story"} for item in data["ideas"])
    assert "https://evil.example/phish" not in json.dumps(data)


def test_unverified_label_without_search(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.x.ai/v1")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    clear_cache()

    def handler(url, payload):
        if url.endswith("/responses"):
            return _Response(200, {"output_text": json.dumps(_rows(url="https://example.com/made-up")), "output": []})
        return _Response(500, {"error": "should not chat"})

    _install(monkeypatch, handler)
    data = auth_client().get("/api/ideas?agent=music").json()
    assert data["source"] == "llm" and data["verified"] is False
    assert data["label"] == UNVERIFIED
    assert all(item["source_url"] is None for item in data["ideas"])


def test_llm_alone_when_search_fails(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.x.ai/v1")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    clear_cache()

    def handler(url, payload):
        if url.endswith("/responses"):
            return _Response(503, {"error": "down"})
        return _Response(200, {"choices": [{"message": {"content": json.dumps(_rows(url="https://example.com/nope"))}}]})

    _install(monkeypatch, handler)
    data = auth_client().get("/api/ideas?agent=videos&refresh=1").json()
    assert data["label"] == UNVERIFIED
    assert all(item["source_url"] is None for item in data["ideas"])


def test_ideas_failure_is_502(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    clear_cache()

    def handler(url, payload):
        return _Response(503, {"error": "down"})

    _install(monkeypatch, handler)
    response = auth_client().get("/api/ideas?agent=videos&refresh=1")
    assert response.status_code == 502
    assert response.json()["detail"] == "Les idées n'ont pas pu être préparées."
    assert "test-key" not in response.text


def test_stream_demo(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    clear_cache()
    response = auth_client().get("/api/ideas?agent=videos&stream=1&refresh=1")
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert '"type": "ideas"' in response.text or '"type":"ideas"' in response.text
    assert "Exemples de démo" in response.text
    assert "Mode démo" in response.text
