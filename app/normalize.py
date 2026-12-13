"""Contrôle de fluidité des sigles pour la synthèse vocale.

Style Ego (validé) : le sigle reste un seul mot, le chiffre qui suit est écrit
en toutes lettres. « GTA 6 » devient « GTA six ». Jamais « G T A ».

Style 8-bit : le skill demande l'espacement des sigles (« IA » → « I A »)
pour éviter les bugs de prononciation de ce mode.
"""

from __future__ import annotations

import re

_ONES = [
    "zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf",
    "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize",
]
_TENS = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}
_FRENCH_CAPS = {
    "ET", "OU", "LE", "LA", "UN", "CES", "DES", "EST", "PAS", "PLUS", "DANS", "POUR",
    "AVEC", "SANS", "SUR", "PAR", "QUE", "QUI", "UNE", "LES", "SON", "SES", "MAIS",
    "DONC", "CAR", "OR", "NI", "SI", "ON", "IL", "AU", "AUX", "DU", "EU", "NE", "EN",
    "CE", "SA", "SE", "TES", "TON", "MON", "MES", "NOS", "VOS", "LUI", "ILS", "ELLE",
    "TU", "VA", "ONT", "AUX", "DIT", "BIEN", "TOUT", "FAIT",
}


def spell_fr(n: int) -> str:
    if n < 0:
        return "moins " + spell_fr(-n)
    if n < 17:
        return _ONES[n]
    if n < 20:
        return "dix-" + _ONES[n - 10]
    if n < 70:
        tens, rest = divmod(n, 10)
        base = _TENS[tens]
        if rest == 0:
            return base
        if rest == 1:
            return base + "-et-un"
        return base + "-" + _ONES[rest]
    if n < 80:
        rest = n - 60
        if rest == 11:
            return "soixante-et-onze"
        return "soixante-" + spell_fr(rest)
    if n < 100:
        rest = n - 80
        if rest == 0:
            return "quatre-vingts"
        return "quatre-vingt-" + spell_fr(rest)
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        base = "cent" if hundreds == 1 else spell_fr(hundreds) + " cent"
        if rest == 0:
            return base + ("s" if hundreds > 1 else "")
        return base + " " + spell_fr(rest)
    if n < 10000:
        thousands, rest = divmod(n, 1000)
        base = "mille" if thousands == 1 else spell_fr(thousands) + " mille"
        if rest == 0:
            return base
        return base + " " + spell_fr(rest)
    return str(n)


def _spell_decimal(raw: str) -> str:
    raw = raw.replace(",", ".")
    if "." in raw:
        whole, frac = raw.split(".", 1)
        words = spell_fr(int(whole or "0"))
        if frac:
            words += " virgule " + " ".join(spell_fr(int(d)) for d in frac[:2])
        return words
    return spell_fr(int(raw))


def _space_token(token: str) -> str:
    prefix = ""
    core = token.strip(".,;:!?")
    punct = token[len(core):] if token.startswith(core) else ""
    if "'" in core:
        prefix, core = core.rsplit("'", 1)
        prefix += "'"
    if core in _FRENCH_CAPS:
        return token
    if core.isalpha() and core.isupper() and 2 <= len(core) <= 6:
        return prefix + " ".join(core) + punct
    return token


def _collapse_spaced(text: str) -> str:
    def repl(match: re.Match) -> str:
        letters = re.findall(r"[A-Z]", match.group(0))
        if 2 <= len(letters) <= 6:
            return "".join(letters)
        return match.group(0)

    return re.sub(r"\b[A-Z](?:\s+[A-Z]){1,5}\b", repl, text)


def normalize_tts(text: str, style: str = "ego") -> str:
    """Prépare le texte dit à voix haute. `style` vaut `8bit` ou autre."""
    spaced = style == "8bit"
    cleaned = (text or "").strip()
    cleaned = cleaned.replace("’", "'")
    cleaned = re.sub(r"\b8[\s-]?bits?\b", "huit bits", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b([A-Z])\.(?:[A-Z]\.)+", lambda m: m.group(0).replace(".", ""), cleaned)

    def percent(match: re.Match) -> str:
        return _spell_decimal(match.group(1)) + " pour cent"

    cleaned = re.sub(r"(\d+(?:[.,]\d+)?)\s*%", percent, cleaned)

    def acro_num(match: re.Match) -> str:
        raw = match.group(1)
        number = spell_fr(int(match.group(2)))
        if raw.isupper():
            acro = raw.upper()
            if spaced:
                acro = " ".join(acro)
            return f"{acro} {number}"
        return f"{raw} {number}"

    cleaned = re.sub(r"\b([A-Za-z]{2,6})\s*(\d{1,4})\b", acro_num, cleaned)
    cleaned = re.sub(r"\b(\d{1,4})\b", lambda m: spell_fr(int(m.group(1))), cleaned)

    if spaced:
        cleaned = " ".join(_space_token(tok) if tok.isupper() else tok for tok in cleaned.split())
    else:
        cleaned = _collapse_spaced(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()
