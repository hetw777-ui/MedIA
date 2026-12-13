"""Chaîne complète : réflexion, voix, rendu, contrôles."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import json

from app.align import align_words
from app.brand import (
    UnsafeURL, brand_summary, build_brand, download_assets, grok_brand_search, merge_search,
)
from app.config import DATA, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, demo_delay_s, demo_mode
from app.db import create_video, get_skill, update_video
from app.normalize import normalize_tts
from app.planner import demo_plan, demo_sections, llm_plan
from app.render.engine import probe, render_video
from app.render.mix import SR, load_audio_wav, loop_audio, loudnorm_file, measure_loudness, mix_ducked, mix_stems, sfx_events, sfx_track, synth_bed, write_wav
from app.imagery import generate_plates
from app.scenes import clean_art, clean_shots, demo_shots, display_word_times, doc_shot_lengths_ok, pause_aligned, readable_words, time_shots
from app.search import search_facts
from app.timeline import build_shots, ensure_question, sentence_spans, shot_lengths_ok
from app.tts import synthesize, voice_samples, word_times_path

log = logging.getLogger("studio.pipeline")

STEPS = [
    ("analyse", "Compréhension du sujet"),
    ("recherche", "Recherche & angles"),
    ("script", "Structure du script"),
    ("univers", "Univers visuel"),
    ("voix", "Voix"),
    ("rendu", "Génération du contenu"),
    ("controles", "Contrôles"),
]


class Job:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.events: list[dict] = []
        self.cond = asyncio.Condition()
        self.video_id = ""


async def emit(job: Job, event: dict) -> None:
    job.events.append(event)
    async with job.cond:
        job.cond.notify_all()


def emit_thread(job: Job, event: dict) -> None:
    future = asyncio.run_coroutine_threadsafe(emit(job, event), job.loop)
    future.result(timeout=30)


async def _stream_text(job: Job, step: str, text: str) -> None:
    delay = demo_delay_s()
    chunk = 18
    for index in range(0, len(text), chunk):
        await emit(job, {"type": "token", "step": step, "text": text[index:index + chunk]})
        if delay:
            await asyncio.sleep(delay)


async def run_job(job: Job, payload: dict, audio_path: Path | None) -> None:
    agent = payload["agent"]
    style = payload["style"]
    subject = payload["subject"].strip()
    if not subject and payload.get("company_url"):
        from urllib.parse import urlparse

        subject = "Présentation de " + (urlparse(payload["company_url"]).hostname or "l'entreprise")
        payload["subject"] = subject
    skill = get_skill(payload["skill_id"]) if payload.get("skill_id") else None
    demo = demo_mode()
    video_id = create_video(agent, style, skill["id"] if skill else None, subject, demo)
    job.video_id = video_id
    work = DATA / "videos" / video_id
    work.mkdir(parents=True, exist_ok=True)
    await emit(job, {"type": "start", "video_id": video_id, "demo": demo, "steps": [{"id": i, "title": t} for i, t in STEPS]})
    try:
        await _produce(job, payload, audio_path, work, video_id, skill, demo)
    except Exception as exc:
        log.exception("job %s", video_id)
        update_video(video_id, status="failed", error=str(exc)[:500])
        await emit(job, {"type": "error", "message": str(exc)[:500]})


async def load_brand(job: Job, company_url: str, work: Path) -> dict:
    """Lit le site, complète par Grok si le site est vide ou illisible, montre la fiche dans le panneau."""
    async def status(text: str) -> None:
        await emit(job, {"type": "token", "step": "recherche", "text": text + "\n"})

    await status(f"Lecture du site de l'entreprise : {company_url}")
    try:
        brand = await build_brand(company_url, on_status=status)
    except UnsafeURL as exc:
        await status(f"Adresse refusée : {exc}")
        return {"ok": False, "url": company_url, "notes": [str(exc)]}
    thin = (not brand.get("ok")) or brand.get("spa") or (brand.get("text_chars", 0) < 300 and not brand.get("offerings"))
    if thin:
        if brand.get("notes"):
            await status("Limite : " + " ".join(brand["notes"]))
        if LLM_API_KEY:
            await status("Le site donne peu d'informations : recherche web Grok pour compléter.")
            try:
                found = await asyncio.wait_for(grok_brand_search(company_url, brand.get("host") or "", LLM_BASE_URL, LLM_API_KEY, LLM_MODEL), 100)
                if found:
                    brand.setdefault("url", company_url)
                    brand = merge_search(brand, found)
                else:
                    await status("La recherche web n'a rien trouvé de fiable sur cette entreprise.")
            except Exception as exc:
                log.info("repli grok marque: %s", exc)
                await status(f"Recherche web indisponible ({type(exc).__name__}).")
        else:
            await status("Pas de clé LLM : pas de recherche web de repli.")
    if brand.get("ok"):
        try:
            brand["assets"] = await download_assets(brand, work / "brand")
        except Exception as exc:
            log.info("images de marque ignorées: %s", exc)
            brand["assets"] = {"logo": "", "images": []}
        await status("")
        await _stream_text(job, "recherche", "FICHE ENTREPRISE\n" + brand_summary(brand))
        (work / "brand.json").write_text(json.dumps({k: v for k, v in brand.items() if k != "lines"}, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        await status("Aucune fiche exploitable : la vidéo sera faite à partir du sujet seul.")
    return brand


async def _produce(job, payload, audio_path, work: Path, video_id: str, skill, demo: bool) -> None:
    agent = payload["agent"]
    style = payload["style"]
    subject = payload["subject"].strip()
    hint = payload.get("duration")
    lyrics = (payload.get("lyrics") or "").strip()

    await emit(job, {"type": "step", "step": "analyse", "status": "running"})
    await emit(job, {"type": "step", "step": "recherche", "status": "running"})
    brand: dict | None = None
    company_url = payload.get("company_url") if agent == "entreprise" else ""
    if company_url:
        brand = await load_brand(job, company_url, work)
        if brand.get("ok") and payload.get("subject_auto", True) and subject.startswith("Présentation de "):
            subject = f"Présenter {brand['name']}"
            update_video(video_id, subject=subject)
        fact = brand_summary(brand) if brand.get("ok") else ""
    else:
        fact = await search_facts(subject)
    await emit(job, {"type": "step", "step": "recherche", "status": "done"})

    if demo:
        plan = demo_plan(subject, agent, style, fact, hint, brand)
        for step, text in demo_sections(subject, agent, style, fact, plan):
            await emit(job, {"type": "step", "step": step, "status": "running"})
            await _stream_text(job, step, text)
            await emit(job, {"type": "step", "step": step, "status": "done"})
    else:
        step_name = "analyse"
        seen = ""

        async def on_token(delta: str) -> None:
            nonlocal step_name, seen
            if "---JSON---" in seen:
                return
            seen += delta
            for title, sid in (("## Analyse", "analyse"), ("## Faits", "recherche"), ("## Script", "script"), ("## Univers", "univers")):
                if title in seen:
                    step_name = sid
            if "---JSON---" in seen:
                visible = delta.split("---JSON---", 1)[0]
                if visible:
                    await emit(job, {"type": "token", "step": step_name, "text": visible})
                return
            await emit(job, {"type": "token", "step": step_name, "text": delta})

        await emit(job, {"type": "step", "step": "analyse", "status": "running"})
        plan, _raw = await llm_plan(subject, agent, style, (skill or {}).get("body") or "", fact, hint, on_token, brand)
        for sid in ("analyse", "recherche", "script", "univers"):
            await emit(job, {"type": "step", "step": sid, "status": "done"})

    sentences = plan["sentences"]
    if brand and brand.get("ok"):
        last = sentences[-1]["display_text"].lower() if sentences else ""
        if brand["name"].lower() not in last and (brand.get("host") or "").lower() not in last:
            host = brand.get("host") or ""
            sentences = list(sentences) + [{
                "display_text": f"Retrouvez {brand['name']} sur {host}.",
                "tts_text": f"Retrouvez {brand['name']} sur {host.replace('.', ' point ')}.",
            }]
    if agent == "music" and lyrics:
        sentences = [{"display_text": line.strip(), "tts_text": line.strip()} for line in lyrics.splitlines() if line.strip()]
    elif agent != "music":
        sentences = ensure_question(sentences)
        for item in sentences:
            item["tts_text"] = normalize_tts(item.get("tts_text") or item["display_text"], style)
    if agent == "music" and not sentences:
        sentences = [{"display_text": subject, "tts_text": subject}]

    await emit(job, {"type": "step", "step": "voix", "status": "running"})
    voice = None
    engine_name = "morceau"
    if agent == "music":
        if audio_path and audio_path.exists():
            samples = load_audio_wav(audio_path)
            length = len(samples) / SR
            duration = float(hint or min(30.0, max(8.0, length)))
            music = loop_audio(samples, duration)
            engine_name = "fichier audio"
        else:
            duration = float(hint or 12.0)
            music = loop_audio(synth_bed("ego", duration + 1.0, seed=11), duration)
            engine_name = "boucle d'exemple"
        await _stream_text(job, "voix", f"Piste : {engine_name}. Durée {duration:.1f} s. Boucle audio fondue sur 0,35 s. Pas de voix-off.")
    else:
        spoken = " ".join(item["tts_text"] for item in sentences)
        wav = work / "voice.wav"
        _engine, note = await synthesize(spoken, wav)
        voice = voice_samples(wav)
        duration = max(3.0, len(voice) / SR)
        if hint and hint > duration:
            duration = min(float(hint), duration + 3.0)
        await _stream_text(job, "voix", f"{note} Durée mesurée : {duration:.1f} s.")
    await emit(job, {"type": "step", "step": "voix", "status": "done"})

    display = " ".join(item["display_text"] for item in sentences)
    doc = agent == "videos" and style == "ego"
    if doc:
        await _produce_doc(job, plan, subject, sentences, voice, duration, work, video_id, demo)
        return
    words, aligner = align_words(str(work / "voice.wav") if voice is not None else "", display, duration)
    spans = sentence_spans(sentences, duration)
    # Si Whisper a parlé, on répartit quand même l'affichage sur le texte lisible.
    _ = words
    shots = build_shots(duration, spans, "music" if agent == "music" else style)
    if not shot_lengths_ok(shots, "music" if agent == "music" else style):
        raise RuntimeError("Le découpage des plans ne respecte pas 3 à 5 secondes.")

    music_bed = music if agent == "music" else synth_bed(style if style != "music" else "ego", duration)
    fx = None if agent == "music" else sfx_track(duration, [s["t0"] for s in shots])
    mixed = mix_stems(voice, music_bed, fx, duration)
    rough = work / "mix-rough.wav"
    final_wav = work / "mix.wav"
    write_wav(rough, mixed)
    loudnorm_file(rough, final_wav)
    levels = measure_loudness(final_wav)

    await emit(job, {"type": "step", "step": "rendu", "status": "running"})
    spec = {
        "style": "music" if agent == "music" else ("dimensions" if style == "dimensions" else "8bit" if style == "8bit" else "entreprise" if agent == "entreprise" else "ego"),
        "duration": duration,
        "universe": plan["universe"],
        "shots": shots,
        "spans": spans,
    }
    if brand and brand.get("ok") and agent == "entreprise":
        assets = brand.get("assets") or {}
        spec["brand"] = {
            "name": brand["name"], "host": brand.get("host") or "", "tagline": brand.get("tagline") or "",
            "location": brand.get("location") or "", "logo": assets.get("logo") or "", "images": assets.get("images") or [],
            "offerings": brand.get("offerings") or [],
        }
    out = work / "video.mp4"

    def progress(frac: float) -> None:
        emit_thread(job, {"type": "progress", "step": "rendu", "value": round(frac, 3)})

    stills = await asyncio.to_thread(render_video, spec, final_wav, out, work, progress)
    await emit(job, {"type": "step", "step": "rendu", "status": "done"})

    await _controls(job, out, levels, aligner, sentences, plan, duration, video_id, stills, demo)


async def _controls(job, out: Path, levels: dict, aligner: str, sentences, plan, duration: float, video_id: str, stills, demo: bool) -> None:
    await emit(job, {"type": "step", "step": "controles", "status": "running"})
    info = probe(out)
    problems = []
    if (info["width"], info["height"]) != (1080, 1920):
        problems.append("résolution")
    if info["pix_fmt"] != "yuv420p" or info["vcodec"] != "h264":
        problems.append("vidéo")
    if abs(info["fps"] - 30) > 0.5:
        problems.append("cadence")
    if info["acodec"] != "aac":
        problems.append("audio")
    if not info["faststart"]:
        problems.append("faststart")
    lufs = levels.get("integrated_lufs")
    peak = levels.get("sample_peak_db")
    if lufs is None or not (-17.5 <= lufs <= -13.0):
        problems.append("LUFS")
    if peak is None or peak > -1.9:
        problems.append("crête")
    script = "\n".join(item["display_text"] for item in sentences)
    summary = (
        f"Fichier {info['width']}×{info['height']}, {info['vcodec']} {info['pix_fmt']}, "
        f"{info['fps']:.0f} i/s, {info['acodec']} {info['sample_rate']} Hz. "
        f"Loudness {lufs if lufs is not None else 'n/d'} LUFS, crête {peak if peak is not None else 'n/d'} dB. "
        f"Alignement sous-titres : {aligner}. "
        + ("Contrôles passés." if not problems else "À revoir : " + ", ".join(problems) + ".")
    )
    await _stream_text(job, "controles", summary)
    await emit(job, {"type": "step", "step": "controles", "status": "done"})
    update_video(
        video_id,
        status="ready" if not problems else "ready",
        script=script,
        caption=plan.get("caption") or "",
        hashtags=plan.get("hashtags") or [],
        duration=duration,
        error="" if not problems else ", ".join(problems),
    )
    await emit(job, {
        "type": "done",
        "video_id": video_id,
        "script": script,
        "caption": plan.get("caption") or "",
        "hashtags": plan.get("hashtags") or [],
        "duration": duration,
        "stills": len(stills),
        "checks": summary,
        "demo": demo,
    })


async def _produce_doc(job, plan, subject: str, sentences, voice, duration: float, work: Path, video_id: str, demo: bool) -> None:
    """Documentaire HD : plan de plans du LLM, calé sur les mots, images par plan, effets et bruitages synchronisés."""
    words_file = word_times_path(work / "voice.wav")
    aligner = "proportionnel"
    aligned: list[dict] = []
    if words_file.exists():
        try:
            aligned = json.loads(words_file.read_text(encoding="utf-8"))
            aligner = "repères de mots de la voix"
        except Exception:
            aligned = []
    if not aligned:
        display_tts = " ".join(item["tts_text"] for item in sentences)
        got, how = align_words(str(work / "voice.wav"), display_tts, duration)
        if how == "whisper":
            aligned, aligner = got, "whisper"
        else:
            aligned = pause_aligned(voice, SR, sentences, duration)
            aligner = "silences de la voix + longueur des mots"
    display_words = readable_words(" ".join(item["display_text"] for item in sentences))
    words = display_word_times(display_words, aligned, duration)

    art = clean_art(plan.get("art"), (plan.get("universe") or {}).get("palette") or {})
    shots = clean_shots(plan.get("raw_shots") or [], art)
    source = "LLM"
    if len(shots) < 3:
        shots = clean_shots(demo_shots(subject, sentences), art)
        source = "local"
    timed = time_shots(shots, words, duration)
    if not doc_shot_lengths_ok(timed):
        raise RuntimeError("Le découpage des plans ne respecte pas 3 à 5 secondes.")

    await emit(job, {"type": "step", "step": "rendu", "status": "running"})
    kinds = sorted({s["shot"] for s in timed})
    await _stream_text(job, "rendu", (
        f"{len(timed)} plans ({source}), {len(kinds)} valeurs de plan : {', '.join(kinds)}. "
        f"Calage : {aligner}. "
    ))
    plates, note = await generate_plates(timed, art, work / "plates")
    await _stream_text(job, "rendu", note + " ")

    events: list[tuple[float, str, float]] = []
    for shot in timed:
        events.append((shot["t0"] if shot["index"] else 0.02, shot["sfx"], 1.0 if not shot.get("derived") else 0.5))
        if shot.get("onscreen") and shot["index"]:
            events.append((shot["t0"] + 0.18, "pop", 0.45))
        if "sparkle" in shot["effects"]:
            events.append((shot["t0"] + 0.6, "shimmer", 0.35))
    fx = sfx_events(duration, events)
    bed = synth_bed("ego", duration)
    mixed = mix_ducked(voice, bed, fx, duration)
    rough = work / "mix-rough.wav"
    final_wav = work / "mix.wav"
    write_wav(rough, mixed)
    loudnorm_file(rough, final_wav)
    levels = measure_loudness(final_wav)

    hook_words = len(readable_words(sentences[0]["display_text"] if sentences else ""))
    spec = {
        "style": "doc",
        "duration": duration,
        "universe": plan.get("universe") or {},
        "art": art,
        "shots": timed,
        "words": words,
        "plates": {i: str(p) for i, p in plates.items()},
        "hook_words": min(hook_words, 14),
        "spans": sentence_spans(sentences, duration),
    }
    (work / "shots.json").write_text(json.dumps({"art": art, "shots": timed}, ensure_ascii=False, indent=1), encoding="utf-8")
    out = work / "video.mp4"

    def progress(frac: float) -> None:
        emit_thread(job, {"type": "progress", "step": "rendu", "value": round(frac, 3)})

    stills = await asyncio.to_thread(render_video, spec, final_wav, out, work, progress)
    await emit(job, {"type": "step", "step": "rendu", "status": "done"})
    await _controls(job, out, levels, aligner, sentences, plan, duration, video_id, stills, demo)
