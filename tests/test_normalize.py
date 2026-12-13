from app.normalize import normalize_tts, spell_fr


def test_french_numbers():
    assert spell_fr(6) == "six"
    assert spell_fr(21) == "vingt-et-un"
    assert spell_fr(71) == "soixante-et-onze"
    assert spell_fr(80) == "quatre-vingts"
    assert spell_fr(81) == "quatre-vingt-un"
    assert spell_fr(99) == "quatre-vingt-dix-neuf"
    assert spell_fr(200) == "deux cents"
    assert spell_fr(201) == "deux cent un"


def test_gta_stays_together():
    text = normalize_tts("Le 10 décembre, GTA 6 décroche 8 trophées.", "ego")
    assert "GTA six" in text
    assert "G T A" not in text
    assert "dix" in text
    assert "huit" in text


def test_ia_not_spaced_in_ego():
    assert normalize_tts("L'IA change le jeu.", "ego") == "L'IA change le jeu."
    assert normalize_tts("G T A revient.", "ego") == "GTA revient."


def test_8bit_spaces_acronyms():
    spoken = normalize_tts("L'IA et le CPU, style 8-bit, à 99 %.", "8bit")
    assert "I A" in spoken
    assert "C P U" in spoken
    assert "huit bits" in spoken
    assert "pour cent" in spoken
