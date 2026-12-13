"""Chaîne complète : réflexion, voix, rendu, contrôles."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.align import align_words
from app.config import DATA, demo_delay_s, demo_mode
from app.db import create_video, get_skill, update_video
from app.normalize import normalize_tts
from app.planner import demo_plan, demo_sections, llm_plan
from app.render.engine import probe, render_video
from app.render.mix import SR, load_audio_wav, loop_audio, loudnorm_file, measure_loudness, mix_stems, sfx_track, synth_bed, write_wav
from app.search import search_facts
from app.timeline import build_shots, ensure_question, sentence_spans, shot_lengths_ok
from app.tts import synthesize, voice_samples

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


async def _produce(job, payload, audio_path, work: Path, video_id: str, skill, demo: bool) -> None:
    agent = payload["agent"]
    style = payload["style"]
    subject = payload["subject"].strip()
    hint = payload.get("duration")
    lyrics = (payload.get("lyrics") or "").strip()

    await emit(job, {"type": "step", "step": "analyse", "status": "running"})
    await emit(job, {"type": "step", "step": "recherche", "status": "running"})
    fact = await search_facts(subject)
    await emit(job, {"type": "step", "step": "recherche", "status": "done"})

    if demo:
        plan = demo_plan(subject, agent, style, fact, hint)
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
        plan, _raw = await llm_plan(subject, agent, style, (skill or {}).get("body") or "", fact, hint, on_token)
        for sid in ("analyse", "recherche", "script", "univers"):
            await emit(job, {"type": "step", "step": sid, "status": "done"})

    sentences = plan["sentences"]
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
    out = work / "video.mp4"

    def progress(frac: float) -> None:
        emit_thread(job, {"type": "progress", "step": "rendu", "value": round(frac, 3)})

    stills = await asyncio.to_thread(render_video, spec, final_wav, out, work, progress)
    await emit(job, {"type": "step", "step": "rendu", "status": "done"})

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
