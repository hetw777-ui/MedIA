import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from app.config import DATA

_lock = threading.Lock()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DATA / "studio.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock, connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS skills (
                id TEXT PRIMARY KEY,
                agent TEXT NOT NULL,
                style TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                body TEXT NOT NULL,
                builtin INTEGER DEFAULT 0,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY,
                agent TEXT NOT NULL,
                style TEXT NOT NULL,
                skill_id TEXT,
                subject TEXT NOT NULL,
                script TEXT DEFAULT '',
                caption TEXT DEFAULT '',
                hashtags TEXT DEFAULT '[]',
                duration REAL DEFAULT 0,
                status TEXT NOT NULL,
                demo INTEGER DEFAULT 0,
                error TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tiktok (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                access_token TEXT,
                refresh_token TEXT,
                open_id TEXT,
                expires_at REAL,
                scope TEXT
            );
            CREATE TABLE IF NOT EXISTS oauth_state (
                state TEXT PRIMARY KEY,
                verifier TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS publishes (
                id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL,
                mode TEXT NOT NULL,
                publish_id TEXT,
                status TEXT,
                detail TEXT DEFAULT '',
                created_at REAL NOT NULL
            );
            """
        )
        # Légende et hashtags modifiés pour la publication (NULL = jamais modifiés).
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(videos)").fetchall()}
        if "publish_caption" not in columns:
            conn.execute("ALTER TABLE videos ADD COLUMN publish_caption TEXT")
        if "publish_hashtags" not in columns:
            conn.execute("ALTER TABLE videos ADD COLUMN publish_hashtags TEXT")


def seed_skills(files: list[tuple[str, str, str, Path]]) -> None:
    now = time.time()
    with _lock, connect() as conn:
        for skill_id, agent, style, path in files:
            exists = conn.execute("SELECT 1 FROM skills WHERE id = ?", (skill_id,)).fetchone()
            if exists:
                continue
            raw = path.read_text(encoding="utf-8")
            name, description = _frontmatter(raw, skill_id)
            conn.execute(
                "INSERT INTO skills (id, agent, style, name, description, body, builtin, updated_at) VALUES (?,?,?,?,?,?,1,?)",
                (skill_id, agent, style, name, description, raw, now),
            )


# Anciens noms affichés -> nouveaux noms. Seuls les skills intégrés gardant leur ancien nom sont renommés.
RENAMED_SKILLS = {
    "tiktok-ego-openai": ("TikTok Ego OpenAI", "Documentaire HD"),
    "tiktok-ego-dimensions": ("TikTok Ego Dimensions", "Croquis Stickman"),
    "documentaire-archives": ("Documentaire archives", "Enquête Archives"),
}


def rename_builtin_skills() -> None:
    with _lock, connect() as conn:
        conn.execute("UPDATE skills SET agent = 'videos' WHERE id = 'pub-dynamique-produit' AND builtin = 1")
    """Renomme les skills déjà enregistrés, sans toucher aux identifiants ni aux skills modifiés par l'utilisateur."""
    with _lock, connect() as conn:
        for skill_id, (old, new) in RENAMED_SKILLS.items():
            conn.execute(
                "UPDATE skills SET name = ? WHERE id = ? AND builtin = 1 AND name = ?",
                (new, skill_id, old),
            )


# Formulations retirées du skill Croquis Stickman (identifiant inchangé : tiktok-ego-dimensions).
SKILL_TEXT_FIXES = [
    ("stickman expressif façon « Steve »", "stickman expressif"),
    ("un stickman (type « Steve ») et", "un stickman et"),
    # « Documentaire archives » renommé « Enquête Archives » (plus de doublon avec « Documentaire HD »).
    ("name: Documentaire archives", "name: Enquête Archives"),
    ("# Skill — Documentaire archives", "# Skill — Enquête Archives"),
    ("pas familier comme le documentaire archives", "pas familier comme l'Enquête Archives"),
    ("Le Stickman (façon « Steve »)", "Le Stickman"),
]


def clean_skill_texts() -> None:
    """Retire les anciennes formulations des skills intégrés déjà enregistrés, sans écraser le reste du texte."""
    with _lock, connect() as conn:
        rows = conn.execute("SELECT id, body FROM skills WHERE builtin = 1").fetchall()
        for row in rows:
            body = row["body"] or ""
            fixed = body
            for old, new in SKILL_TEXT_FIXES:
                fixed = fixed.replace(old, new)
            if fixed != body:
                conn.execute(
                    "UPDATE skills SET body = ?, updated_at = ? WHERE id = ?",
                    (fixed, time.time(), row["id"]),
                )


def _frontmatter(raw: str, fallback: str) -> tuple[str, str]:
    name, description = fallback, ""
    if raw.startswith("---"):
        end = raw.find("\n---", 3)
        if end != -1:
            for line in raw[3:end].splitlines():
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip().strip("\"'")
                elif line.startswith("description:"):
                    description = line.split(":", 1)[1].strip().strip("\"'")
    return name, description[:280]


def list_skills() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT id, agent, style, name, description, builtin, updated_at FROM skills ORDER BY builtin DESC, name").fetchall()
    return [dict(row) for row in rows]


def get_skill(skill_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
    return dict(row) if row else None


def default_skill(agent: str, style: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM skills WHERE agent = ? AND style = ? ORDER BY builtin DESC LIMIT 1",
            (agent, style),
        ).fetchone()
    return dict(row) if row else None


def save_skill(skill_id: str, name: str, body: str, description: str | None = None) -> dict | None:
    current = get_skill(skill_id)
    if not current:
        return None
    parsed_name, parsed_desc = _frontmatter(body, name or current["name"])
    with _lock, connect() as conn:
        conn.execute(
            "UPDATE skills SET name = ?, description = ?, body = ?, updated_at = ? WHERE id = ?",
            (name or parsed_name, description if description is not None else (parsed_desc or current["description"]), body, time.time(), skill_id),
        )
    return get_skill(skill_id)


def create_skill(agent: str, style: str, name: str, body: str, builtin: int = 0) -> dict:
    skill_id = "skill-" + uuid.uuid4().hex[:10]
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO skills (id, agent, style, name, description, body, builtin, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (skill_id, agent, style or "custom", name, "", body, builtin, time.time()),
        )
    return get_skill(skill_id)


def create_video(agent: str, style: str, skill_id: str | None, subject: str, demo: bool) -> str:
    video_id = uuid.uuid4().hex[:12]
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO videos (id, agent, style, skill_id, subject, status, demo, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (video_id, agent, style, skill_id, subject, "running", 1 if demo else 0, time.time()),
        )
    return video_id


def update_video(video_id: str, **fields) -> None:
    if not fields:
        return
    if "hashtags" in fields and not isinstance(fields["hashtags"], str):
        fields["hashtags"] = json.dumps(fields["hashtags"], ensure_ascii=False)
    keys = ", ".join(f"{key} = ?" for key in fields)
    with _lock, connect() as conn:
        conn.execute(f"UPDATE videos SET {keys} WHERE id = ?", (*fields.values(), video_id))


def save_publish_draft(video_id: str, caption: str, hashtags: list[str]) -> None:
    with _lock, connect() as conn:
        conn.execute(
            "UPDATE videos SET publish_caption = ?, publish_hashtags = ? WHERE id = ?",
            (caption, json.dumps(hashtags, ensure_ascii=False), video_id),
        )


def get_video(video_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
    if not row:
        return None
    data = dict(row)
    try:
        data["hashtags"] = json.loads(data.get("hashtags") or "[]")
    except json.JSONDecodeError:
        data["hashtags"] = []
    if data.get("publish_hashtags") is not None:
        try:
            data["publish_hashtags"] = json.loads(data["publish_hashtags"] or "[]")
        except json.JSONDecodeError:
            data["publish_hashtags"] = []
    return data


def list_videos() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM videos ORDER BY created_at DESC LIMIT 80").fetchall()
    items = []
    for row in rows:
        data = dict(row)
        try:
            data["hashtags"] = json.loads(data.get("hashtags") or "[]")
        except json.JSONDecodeError:
            data["hashtags"] = []
        items.append(data)
    return items


def save_oauth_state(state: str, verifier: str) -> None:
    with _lock, connect() as conn:
        conn.execute("DELETE FROM oauth_state WHERE created_at < ?", (time.time() - 900,))
        conn.execute(
            "INSERT OR REPLACE INTO oauth_state (state, verifier, created_at) VALUES (?,?,?)",
            (state, verifier, time.time()),
        )


def pop_oauth_state(state: str) -> str | None:
    with _lock, connect() as conn:
        row = conn.execute("SELECT verifier FROM oauth_state WHERE state = ?", (state,)).fetchone()
        conn.execute("DELETE FROM oauth_state WHERE state = ?", (state,))
    return row["verifier"] if row else None


def save_tiktok_token(access: str, refresh: str, open_id: str, expires_in: int, scope: str) -> None:
    with _lock, connect() as conn:
        conn.execute(
            """
            INSERT INTO tiktok (id, access_token, refresh_token, open_id, expires_at, scope)
            VALUES (1,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
              access_token = excluded.access_token,
              refresh_token = excluded.refresh_token,
              open_id = excluded.open_id,
              expires_at = excluded.expires_at,
              scope = excluded.scope
            """,
            (access, refresh, open_id, time.time() + max(60, int(expires_in or 0)) - 120, scope),
        )


def get_tiktok_token() -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM tiktok WHERE id = 1").fetchone()
    return dict(row) if row else None


def clear_tiktok_token() -> None:
    with _lock, connect() as conn:
        conn.execute("DELETE FROM tiktok")


def save_publish(video_id: str, mode: str, publish_id: str, status: str, detail: str = "") -> str:
    row_id = uuid.uuid4().hex[:12]
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO publishes (id, video_id, mode, publish_id, status, detail, created_at) VALUES (?,?,?,?,?,?,?)",
            (row_id, video_id, mode, publish_id, status, detail, time.time()),
        )
    return row_id


def update_publish(row_id: str, status: str, detail: str) -> None:
    with _lock, connect() as conn:
        conn.execute("UPDATE publishes SET status = ?, detail = ? WHERE id = ?", (status, detail, row_id))
