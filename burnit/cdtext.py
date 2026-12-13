"""CD-Text: the disc's name and artist, and each track's, written onto an audio CD for the
players that show them.

CD-Text is Latin-1 (ISO 8859-1), and a disc has room for about 3,000 characters of it: 253
packs of 12 bytes for the titles and the performers together, each string ending in a zero.
Names that won't all fit are shortened, every one alike, until they do.

On Linux, wodim writes it from an .inf file beside each track's WAV (as cdda2wav makes them).
"""

from __future__ import annotations

import math
import re
import unicodedata

MAX_PACKS = 253  # text packs in one CD-Text block, after the 3 that say how big it is
PACK_BYTES = 12
LIMITS = (80, 60, 40, 30, 20, 12, 8)  # characters a name is cut to, until they all fit

# Punctuation that Latin-1 lacks, swapped for what it has.
SWAPS = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"', "‟": '"',
                       "–": "-", "—": "-", "‐": "-", "‑": "-", "−": "-", "…": "...", "•": "·", "™": "(TM)",
                       # Letters with a stroke, which don't come apart into a letter and an accent
                       "Đ": "D", "đ": "d", "Ł": "L", "ł": "l", "Ħ": "H", "ħ": "h", "Ŧ": "T", "ŧ": "t",
                       "ı": "i", "Œ": "OE", "œ": "oe"})


def disc_performer(performers: list[str]) -> str:
    """Who the whole disc is by: the one artist on every track, otherwise Various Artists."""
    named = {p.strip() for p in performers if p and p.strip()}
    if not named:
        return ""
    return named.pop() if len(named) == 1 else "Various Artists"


def latin1(text: str) -> str:
    """The text as CD-Text can hold it: Latin-1 letters kept, accents on others dropped
    (Đ stays a D), and what has no Latin-1 likeness (emoji, other alphabets) left out."""
    text = unicodedata.normalize("NFC", (text or "").translate(SWAPS))
    out = []
    for ch in text:
        if ord(ch) < 32 or ord(ch) == 127:
            out.append(" ")
            continue
        try:
            ch.encode("latin-1")
            out.append(ch)
        except UnicodeEncodeError:
            base = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode("ascii")
            out.append(base)
    return " ".join("".join(out).split())


def packs(strings: list[str]) -> int:
    """How many 12-byte packs these strings take, each ending in a zero."""
    return math.ceil(sum(len(s.encode("latin-1")) + 1 for s in strings) / PACK_BYTES)


def fit(disc_title: str, disc_artist: str, tracks: list[tuple[str, str]]) -> tuple[str, str, list[tuple[str, str]]]:
    """The disc's and tracks' (title, artist) as Latin-1, shortened alike until they fit on the disc."""
    names = [(latin1(disc_title), latin1(disc_artist))] + [(latin1(t), latin1(a)) for t, a in tracks]
    for limit in LIMITS:
        cut = [(t[:limit].rstrip(), a[:limit].rstrip()) for t, a in names]
        if packs([t for t, _ in cut]) + packs([a for _, a in cut]) <= MAX_PACKS:
            break
    return cut[0][0], cut[0][1], cut[1:]


def inf_value(text: str) -> str:
    """A value for an .inf file: wodim keeps what's between the first and last single quote."""
    return "'" + re.sub(r"[\r\n]+", " ", text) + "'"


def inf_file(disc_title: str, disc_artist: str, title: str, artist: str, number: int, data_bytes: int) -> bytes:
    """One track's .inf, as wodim -useinfo -text reads it. data_bytes is the length of the track's
    audio, which wodim needs to know (it won't take the track without it)."""
    sectors, rest = divmod(data_bytes, 2352)
    lines = [
        "# CD-Text for this track, written by BurnIT for wodim -useinfo -text",
        f"Albumperformer=\t{inf_value(disc_artist)}",
        f"Performer=\t{inf_value(artist)}",
        f"Albumtitle=\t{inf_value(disc_title)}",
        f"Tracktitle=\t{inf_value(title)}",
        f"Tracknumber=\t{number}",
        "# track length in sectors (1/75 seconds each), rest samples",
        f"Tracklength=\t{sectors}, {rest // 4}",
        "Pre-emphasis=\tno",
        "Channels=\t2",
        "Copy_permitted=\tyes",
        "Endianess=\tlittle",
    ]
    return ("\n".join(lines) + "\n").encode("latin-1")
