from app.timeline import build_shots, ensure_question, sentence_spans, shot_lengths_ok


def test_question_and_shots():
    sentences = ensure_question([{"display_text": "Le sujet compte", "tts_text": "Le sujet compte"}])
    assert sentences[0]["display_text"].endswith("?")
    spans = sentence_spans(sentences * 4, 16)
    shots = build_shots(16, spans, "ego")
    assert shot_lengths_ok(shots, "ego")
    assert shots[0]["t0"] == 0
    cameras = [shot["camera"] for shot in shots]
    assert len(set(cameras)) >= 3


def test_music_has_no_cut():
    spans = sentence_spans([{"display_text": "Refrain", "tts_text": "Refrain"}], 15)
    shots = build_shots(15, spans, "music")
    assert shot_lengths_ok(shots, "music")
    assert len(shots) == 1
