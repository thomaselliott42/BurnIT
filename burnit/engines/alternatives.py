"""Choosing another upload of a song when the first one can't be downloaded.

Rules, in order:
  * never a music video, and never a live recording (concerts, sessions, TV spots,
    anything with an audience);
  * never a cover, remix, sped-up/slowed edit, karaoke or instrumental, or a long loop;
  * prefer lyric videos, then studio audio (official audio, YouTube's auto-generated
    "- Topic" uploads), then anything else that's left;
  * it has to be the same song: the title must match, and the length must be close.

Words that are part of the song's own name don't count against a candidate, so
"Live Forever" or "Video Games" can still be found.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

LIVE = [
    r"\blive\b", r"\bconcert\b", r"\btour\b", r"\bfestival\b", r"\bunplugged\b", r"\bperformance\b",
    r"\bperforms?\b", r"\bperformed\b", r"\bsessions?\b", r"\baudience\b", r"\bcrowd\b", r"\bon stage\b",
    r"\bglastonbury\b", r"\bcoachella\b", r"\blollapalooza\b", r"\breading festival\b", r"\btiny desk\b",
    r"\blive lounge\b", r"\bmtv\b", r"\bsnl\b", r"\bkimmel\b", r"\bfallon\b", r"\bcolbert\b", r"\bjools\b",
    r"\bkexp\b", r"\bcolors show\b", r"\bfull set\b", r"\bin concert\b", r"\bamas\b", r"\bgrammys?\b",
    r"\bbrit awards\b", r"\bvmas?\b", r"\bat the bbc\b", r"\bfrom the basement\b", r"\breh[ea]arsal\b",
    r"\bbootleg\b", r"\bfan ?cam\b", r"\bpro ?shot\b", r"\ben vivo\b", r"\bao vivo\b",
]
MUSIC_VIDEO = [
    r"\bofficial (music )?video\b", r"\bmusic video\b", r"\bvideo\b", r"\bofficial mv\b",
    r"\bm/v\b", r"\bmv\b", r"\bvideo oficial\b", r"\bclip officiel\b", r"\bvideoclip\b", r"\bvideo clip\b",
    r"\bdance video\b", r"\bdirector'?s cut\b", r"\bshort film\b", r"\b4k video\b", r"\bhd video\b",
    r"\bofficial hd video\b", r"\bvertical video\b", r"\bbehind the scenes\b", r"\bmaking of\b",
]
NOT_THE_SONG = [
    r"\bcover\b", r"\bkaraoke\b", r"\binstrumental\b", r"\bremix\b", r"\bsped ?up\b", r"\bslowed\b",
    r"\breverb\b", r"\bnightcore\b", r"\b8d\b", r"\bbass ?boosted\b", r"\breaction\b", r"\breacts?\b",
    r"\btutorial\b", r"\blesson\b", r"\bhow to play\b", r"\bpiano version\b", r"\bguitar\b", r"\bdrum\b",
    r"\b\d+\s*hours?\b", r"\bloop(ed)?\b", r"\bmashup\b", r"\bmedley\b", r"\bextended\b", r"\bbreakdown\b",
    r"\banalysis\b", r"\bexplained\b", r"\bunreleased\b", r"\bsnippet\b", r"\bpreview\b", r"\bteaser\b",
    r"\btrailer\b", r"\bdemo version\b", r"\bacapella\b", r"\ba cappella\b", r"\bvocals only\b",
    r"\bbacking track\b", r"\bminus one\b", r"\bparody\b", r"\bshorts?\b", r"#shorts",
]
LYRIC = [r"\blyrics?\b", r"\blyric video\b", r"\bletra\b", r"\bparoles\b", r"\btesto\b", r"\bsongtext\b"]
AUDIO = [r"\bofficial audio\b", r"\baudio\b", r"\bvisuali[sz]er\b", r"\bfull song\b", r"\bhq\b", r"\bremaster(ed)?\b"]


@dataclass
class Candidate:
    id: str
    title: str
    channel: str
    duration: float  # 0 if unknown


@dataclass
class Verdict:
    ok: bool
    score: float
    kind: str    # lyric | audio | other | rejected
    reason: str  # why it was rejected, for tests and debugging


def fold(text: str) -> str:
    """Lowercase, accents off, punctuation to spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("’", "'")
    return " ".join(re.sub(r"[^\w'/#]+", " ", text).split())


def words(text: str) -> list[str]:
    return [w for w in re.split(r"[^\w']+", fold(text)) if w]


def song_name(title: str) -> str:
    """The song itself, without bracketed extras or "Artist - " in front."""
    t = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", title or "")
    t = re.sub(r"\b(ft|feat|featuring)\.?\s.*$", " ", t, flags=re.I)
    if " - " in t:
        t = t.split(" - ", 1)[1]
    return " ".join(t.split())


def _any(patterns: list[str], text: str) -> str:
    for p in patterns:
        if re.search(p, text):
            return p
    return ""


def judge(c: Candidate, title: str, artist: str, duration: float) -> Verdict:
    """Is this a usable copy of the song, and how good a pick is it?"""
    name = song_name(title)
    text = fold(c.title)
    # Take the song's own name and the artist out before looking for warning words, so a
    # song called "Live Forever" or "Video Games" isn't mistaken for a live set or a video.
    rest = f" {text} "
    for phrase in sorted({fold(name), fold(artist)}, key=len, reverse=True):
        if phrase:
            rest = rest.replace(f" {phrase} ", " ")
    rest = re.sub(r"\blyrics? video\b", "lyrics", rest)

    for group, label in ((LIVE, "live"), (MUSIC_VIDEO, "music video"), (NOT_THE_SONG, "not the song")):
        hit = _any(group, rest)
        if hit:
            return Verdict(False, 0, "rejected", f"{label}: {hit}")

    wanted = [w for w in words(name) if len(w) > 1 or name.strip().isdigit()] or words(name)
    if not wanted:
        return Verdict(False, 0, "rejected", "no song name to match")
    have = set(words(c.title))
    matched = sum(1 for w in wanted if w in have) / len(wanted)
    if matched < 0.75:
        return Verdict(False, 0, "rejected", f"title doesn't match ({matched:.0%})")

    artist_words = [w for w in words(artist) if w not in ("vevo", "official", "topic", "music")]
    channel = fold(c.channel)
    artist_hit = bool(artist_words) and all(w in have or w in channel.split() for w in artist_words)

    if duration > 0 and c.duration > 0:
        diff = abs(c.duration - duration)
        allowed = max(15.0, duration * 0.10)
        if diff > allowed:
            return Verdict(False, 0, "rejected", f"length differs by {diff:.0f} s")
        closeness = 1 - diff / allowed
    else:
        closeness = 0.3  # unknown length: allowed, but not favoured

    if _any(LYRIC, text):
        kind, score = "lyric", 30.0
    elif channel.endswith(" topic") or _any(AUDIO, text):
        kind, score = "audio", 22.0
    else:
        kind, score = "other", 10.0
    score += 10 * closeness + 8 * matched + (6 if artist_hit else 0)
    if not artist_hit and artist_words:
        score -= 4
    return Verdict(True, round(score, 2), kind, "")


def choose(candidates: list[Candidate], title: str, artist: str, duration: float,
           exclude: set[str] = frozenset()) -> tuple[Candidate, Verdict] | None:
    best = None
    for c in candidates:
        if not c.id or c.id in exclude:
            continue
        v = judge(c, title, artist, duration)
        if v.ok and (best is None or v.score > best[1].score):
            best = (c, v)
    return best


def queries(title: str, artist: str) -> list[str]:
    """What to search for, best first."""
    name = song_name(title) or title
    who = re.sub(r"\s*-\s*topic$", "", artist or "", flags=re.I)
    who = re.sub(r"vevo$", "", who, flags=re.I).strip()
    base = f"{who} {name}".strip()
    return [f"{base} lyrics", f"{base} audio", base]
