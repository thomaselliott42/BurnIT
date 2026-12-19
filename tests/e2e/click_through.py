"""Click through every screen of the real window code, in headless Chrome.

    python tests/e2e/click_through.py                    # against the real Python backend (demo engine)
    python tests/e2e/click_through.py --backend preview  # against the browser preview (mock.js)
    python tests/e2e/click_through.py --shots shots/     # also save a screenshot of each screen

Needs Playwright:  pip install playwright  then  python -m playwright install chromium
(or pass --chrome with the path to an installed Chrome).

pywebview needs a desktop, so for the Python backend the app's own local server runs the
same Api object main.py uses, and fake_pywebview.js plays pywebview's part in the page.
The script fails on any console error or on any screen that doesn't show up.
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import bottle

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from urllib.parse import urlparse  # noqa: E402
from urllib.request import url2pathname  # noqa: E402

import burnit.controller  # noqa: E402
from burnit.api import Api  # noqa: E402
from burnit.app import create  # noqa: E402
from burnit.audio import Ffmpeg  # noqa: E402
from burnit.publisher import StatePublisher  # noqa: E402


class PickerWindow:
    """Where the Api opens the system's dialogs, pywebview's window would: this one's file picker
    picks the given files (each pick the next list of them, the last one again after that), and its
    save dialog saves into the given folder under the name it suggests."""

    def __init__(self, picks, save_to: Path | None = None):
        self.picks = [tuple(str(f) for f in files) for files in picks] or [()]
        self.save_to = save_to

    def create_file_dialog(self, dialog_type=10, directory="", allow_multiple=False, save_filename="", file_types=()):
        import webview

        if dialog_type == webview.FileDialog.SAVE:
            return str(self.save_to / save_filename) if self.save_to else None
        return self.picks.pop(0) if len(self.picks) > 1 else self.picks[0]


class Shim:
    """The real controller and Api, with the state kept for the page to collect."""

    def __init__(self, app, picks=(), save_to: Path | None = None):
        self.api = Api(app.controller)
        self.api._attach(PickerWindow(picks, save_to))
        self.version, self.app = 0, None
        self.library, self.library_version = None, 0
        self.changed = threading.Condition()
        app.controller.set_publisher(StatePublisher(self._push).publish)
        server = app.server.app
        server.route("/__methods", "GET", lambda: json.dumps(self.methods()))
        server.route("/__state", "GET", self._state)
        server.route("/__call", "POST", self._call)

    def _push(self, snapshot: dict) -> None:
        with self.changed:
            self.version += 1
            self.app = json.loads(json.dumps(snapshot))  # what pywebview would send
            # Like main.py: the library goes by itself, and (as pywebview does) only when it changed.
            library = self.app.pop("library")
            if library != self.library:
                self.library, self.library_version = library, self.version
            self.changed.notify_all()

    def methods(self) -> list[str]:
        # The same rule pywebview uses: public methods become pywebview.api.<name>.
        return [n for n in dir(self.api) if not n.startswith("_") and inspect.ismethod(getattr(self.api, n))]

    def _state(self):
        version = int(bottle.request.query.get("v") or 0)
        with self.changed:
            self.changed.wait_for(lambda: self.version > version, timeout=1.0)
            bottle.response.content_type = "application/json"
            library = self.library if self.library_version > version else None
            return json.dumps({"v": self.version, "app": self.app, "library": library})

    def _call(self):
        body = bottle.request.json
        bottle.response.content_type = "application/json"
        if body["name"] not in self.methods():
            bottle.response.status = 500
            return json.dumps({"error": "no such command"})
        try:
            return json.dumps({"result": getattr(self.api, body["name"])(*body["args"])})
        except Exception as e:  # the promise rejects, like pywebview
            bottle.response.status = 500
            return json.dumps({"error": f"{type(e).__name__}: {e}"})


def shim_script() -> str:
    import webview  # pywebview's own shared-state code, so the test uses the real thing

    state_js = (Path(webview.__file__).parent / "js" / "state.js").read_text(encoding="utf-8")
    state_js = state_js.replace("'%(state)s'", "'{}'")
    return (Path(__file__).parent / "fake_pywebview.js").read_text(encoding="utf-8").replace("/*STATE_JS*/", state_js)


def click_through(page, shot, problems: list[str], python: bool, saved: Path | None = None) -> None:
    def wait_text(text: str, timeout: float = 30):
        page.get_by_text(text, exact=False).first.wait_for(timeout=timeout * 1000)

    def expect(cond: bool, what: str):
        if not cond:
            problems.append(what)
            print("  FAIL:", what)

    def add(link: str):
        page.fill("#url", link)
        page.press("#url", "Enter")
        time.sleep(0.2)

    def drag_disc(selector: str, turns: float = 1.2, steps: int = 30):
        box = page.locator(selector).first.bounding_box()
        cx, cy, r = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["width"] * 0.36
        import math
        page.mouse.move(cx + r, cy)
        page.mouse.down()
        for i in range(1, steps + 1):
            a = 2 * math.pi * turns * i / steps
            page.mouse.move(cx + r * math.cos(a), cy + r * math.sin(a))
            time.sleep(0.012)
        for i in range(steps, 0, -1):  # and back again: backwards
            a = 2 * math.pi * turns * i / steps
            page.mouse.move(cx + r * math.cos(a), cy + r * math.sin(a))
            time.sleep(0.012)
        page.mouse.up()

    def rotation(selector: str) -> str:
        return page.evaluate(f"() => document.querySelector({json.dumps(selector)}).style.transform")

    # First run
    wait_text("Welcome to BurnIT")
    shot("01-setup")
    wait_text("All set", 60)
    page.click("text=Continue to library")
    wait_text("Previously burnt")
    expect(page.locator(".disc-card").count() == 4, "library shows the 4 seeded discs")
    expect(page.locator("[data-action=editDisc]").count() == 1, "the library offers Edit a disc")
    page.mouse.click(5, 300)  # a first click lets the page make sound

    # The hero disc speeds up on hover and coasts back down, rather than jumping
    before = rotation("[data-spin=hero]")
    page.hover(".hero h1")
    time.sleep(0.6)
    page.mouse.move(5, 5)
    time.sleep(0.2)
    expect(rotation("[data-spin=hero]") != before, "the hero disc turns")
    shot("02-library")

    # Holding and spinning a shelf disc scratches it instead of opening it
    drag_disc(".disc-card [data-spin=shelf]")
    time.sleep(0.3)
    expect(page.locator(".shelf").count() == 1, "scratching a library disc doesn't open it")

    # Opening a library disc downloads nothing until you burn
    page.locator(".disc-card").first.click()
    wait_text("Music URLs")
    time.sleep(0.6)
    chips = page.locator(".track .chip").all_inner_texts()
    expect(chips and all("when you burn" in c for c in chips), f"reopened tracks wait to download ({chips[:3]})")
    page.click("[data-nav=library]")
    page.click("[data-action=newDisc]")
    wait_text("Music URLs")
    try:  # the screen changes at once, and the empty disc follows from Python
        page.wait_for_function("() => !document.querySelector('.track')", timeout=5000)
    except Exception:
        pass
    expect(page.locator(".track").count() == 0, "starting a new disc clears the list")

    # Fill a disc: a normal link, one that fails once, a private video, a playlist, a blocked one
    for link in ["https://www.youtube.com/watch?v=abc123", "https://youtu.be/flaky1",
                 "https://www.youtube.com/watch?v=private9", "https://www.youtube.com/playlist?list=PL1",
                 "https://www.youtube.com/watch?v=region7"]:
        add(link)
    add("not a link")
    expect(page.inner_text("[data-bind=addError]").strip() != "", "a bad link shows an error")
    add("https://youtu.be/abc123")
    expect("already" in page.inner_text("[data-bind=addError]").lower(), "the same video by another link is refused")
    page.fill("#url", "")
    page.evaluate("""() => {  // paste anywhere, and drop a link on the window
        const dt = new DataTransfer(); dt.setData('text/plain', 'https://youtu.be/pasted01');
        document.body.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true}));
        const dd = new DataTransfer(); dd.setData('text/uri-list', 'https://youtu.be/dropped01');
        document.body.dispatchEvent(new DragEvent('drop', {dataTransfer: dd, bubbles: true}));
    }""")
    page.fill("#disc-name", "Road trip '26 <b>bold</b>")
    page.press("#disc-name", "Enter")
    time.sleep(0.8)
    shot("03-burn-filling")
    page.wait_for_function("() => document.querySelectorAll('.track').length === 9", timeout=20000)
    page.wait_for_function("() => !document.body.innerText.match(/Downloading|Queued|Reading/)", timeout=60000)
    expect(page.locator(".track b").count() == 0, "titles and names are shown as text, not HTML")

    # Listen to a downloaded song, then stop it (the disc may be playing one of its songs already)
    page.locator("button.badge.play:not(.on)").first.click()
    time.sleep(0.5)
    expect(page.locator("button.badge.play.on").count() == 1, "a ready track can be played")
    shot("04-burn-listening")
    page.locator("button.badge.play.on").first.click()
    time.sleep(0.2)
    expect(page.locator("button.badge.play.on").count() == 0, "clicking again stops it")

    # Click the disc on a song's ring: that song plays. Hold it anywhere: it scratches from there
    def on_disc(index: int, where: float = 0.5) -> dict:
        return page.evaluate("""([index, where]) => {
            const st = BurnIT.snapshot(), el = document.querySelector('[data-spin=capacity]');
            const songs = st.disc.tracks.filter(t => t.fits && t.start !== null && t.key && t.status === 'ready');
            const t = songs[index], b = el.getBoundingClientRect();
            const r = BurnIT.disc.radius(t.start + (t.end - t.start) * where, st.capacity.capacity) / 100 * el.offsetWidth / 2;
            return {x: b.left + b.width / 2 + r, y: b.top + b.height / 2, title: t.title};
        }""", [index, where])

    def playing_title() -> str:
        row = page.locator(".track", has=page.locator("button.badge.play.on"))
        return row.locator(".title").inner_text() if row.count() == 1 else ""

    third = on_disc(2)
    page.mouse.click(third["x"], third["y"])
    page.wait_for_function("() => document.querySelectorAll('button.badge.play.on').length === 1", timeout=5000)
    expect(playing_title() == third["title"], f"clicking the disc plays the song there ({playing_title()!r})")
    first = on_disc(0)
    page.mouse.move(first["x"], first["y"])
    page.mouse.down()
    time.sleep(0.6)  # held, not clicked
    tip = page.locator("[data-needle]").inner_text()
    expect(third["title"] in tip and "Track 3 of" in tip, f"holding the disc scratches from what's playing ({tip})")
    page.mouse.up()
    time.sleep(0.3)
    expect(playing_title() == third["title"], "letting go plays on from there")
    box = page.locator("[data-spin=capacity]").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()  # by its very centre
    time.sleep(0.6)
    tip = page.locator("[data-needle]").inner_text()
    expect(third["title"] in tip, f"holding the disc by its centre scratches the music too ({tip})")
    page.mouse.up()
    page.locator("button.badge.play.on").first.click()
    time.sleep(0.2)

    # Rename a track
    page.locator(".track [data-action=rename]").first.click()
    page.wait_for_selector("[data-input=trackTitle]")
    page.fill("[data-input=trackTitle]", "Our song")
    page.press("[data-input=trackTitle]", "Enter")
    page.wait_for_function("() => [...document.querySelectorAll('.track .title')].some(e => e.textContent === 'Our song')", timeout=5000)

    # Scratch the capacity disc, then leave the page while it's still coasting: the sound stops
    drag_disc("[data-spin=capacity]")

    # Hold it and spin it fast: the needle skims on through the songs, and shows where it is
    def needle_at() -> float:
        m = re.search(r"Track (\d+) of \d+ · .* · (\d+):(\d\d) of", page.locator("[data-needle]").inner_text())
        expect(m is not None, "holding the disc shows which track the needle is on")
        return int(m.group(1)) * 100000 + int(m.group(2)) * 60 + int(m.group(3))  # in disc order

    box = page.locator("[data-spin=capacity]").bounding_box()
    width = page.evaluate("document.querySelector('[data-spin=capacity]').offsetWidth")
    # 40% of the way out: just past the clear middle, a minute or two into the first song
    cx, cy, r = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, 0.40 * width / 2
    page.mouse.move(cx + r, cy)
    page.mouse.down()
    time.sleep(0.2)
    pressed = needle_at()
    expect(page.locator(".disc .needle").count() == 1 and page.locator(".track.skim").count() == 1,
           "the needle shows on the disc and its track is lit up")
    for i in range(1, 49):  # four quick turns
        page.mouse.move(cx + r * math.cos(i * math.pi / 6), cy + r * math.sin(i * math.pi / 6))
        time.sleep(0.012)
    skimmed = needle_at()
    expect(skimmed - pressed >= 20, f"spinning fast skims ahead through the music ({pressed} to {skimmed})")
    time.sleep(0.3)  # held still, then let go: no throw
    page.mouse.up()
    time.sleep(0.3)
    expect(page.locator(".disc .needle").count() == 0 and page.locator(".track.skim").count() == 0,
           "letting go puts the disc back as it was")
    box = page.locator("[data-spin=capacity]").bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(cx + 60, cy)
    page.mouse.down()
    for i in range(1, 10):  # a quick throw
        page.mouse.move(cx + 60 * math.cos(i * 0.5), cy + 60 * math.sin(i * 0.5))
        time.sleep(0.016)
    page.mouse.up()
    page.click("[data-nav=library]")
    time.sleep(0.2)
    expect(not page.evaluate("BurnIT.scratch.busy()"), "a disc's sound stops when you leave its page")
    page.click("[data-nav=burn]")
    wait_text("Music URLs")

    # Songs already on this computer: Add files (the picker picks two), and dropping files on the window
    page.click("[data-action=chooseFiles]")
    page.wait_for_function("() => document.querySelectorAll('.track').length === 11", timeout=20000)
    page.wait_for_function("() => !document.body.innerText.match(/Copying \\d|Waiting to copy|Reading file/)", timeout=60000)
    titles = page.locator(".track .title").all_inner_texts()
    expect("Night Drive" in titles and "Paper Planes" in titles, f"picked files become tracks ({titles[-2:]})")
    expect(page.locator(".track .chip:has-text('Ready')").count() >= 2, "picked files are copied in and ready")
    if not python:  # in the app, Python takes dropped files (with their paths) straight from the system
        page.evaluate("""() => {
            const dt = new DataTransfer();
            dt.items.add(new File(['x'], '03 - Dropped In.wav', {type: 'audio/wav'}));
            dt.items.add(new File(['x'], 'notes.txt', {type: 'text/plain'}));
            document.body.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
        }""")
        page.wait_for_function("() => document.querySelectorAll('.track').length === 12", timeout=20000)
        expect("notes.txt" in page.inner_text("#toast"), "a dropped file that isn't music is called out")
    shot("04b-burn-files")
    for title in ["Night Drive", "Paper Planes", "Dropped In"]:
        row = page.locator(".track", has=page.locator(".title", has_text=title))
        if row.count():
            row.locator("[data-action=remove]").click()
            time.sleep(0.3)
    page.wait_for_function("() => document.querySelectorAll('.track').length === 9", timeout=10000)

    # A disc image: a CUE sheet's tracks come in with their names, cut out of its .bin
    if python:
        page.click("[data-action=chooseFiles]")  # the picker's second pick is Live at Home.cue
    else:
        page.evaluate("""() => {
            const dt = new DataTransfer();
            dt.items.add(new File(['x'], 'Live at Home.cue', {type: 'application/x-cue'}));
            document.body.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
        }""")
    page.wait_for_function("() => document.querySelectorAll('.track').length === 12", timeout=20000)
    page.wait_for_function("() => !document.body.innerText.match(/Copying \\d|Waiting to copy|Reading file/)", timeout=60000)
    titles = page.locator(".track .title").all_inner_texts()
    expect(titles[-3:] == ["Opening", "In Between", "Closing Time"], f"a disc image's tracks keep their names ({titles[-3:]})")
    expect(page.locator(".track:has-text('Closing Time') .chip:has-text('Ready')").count() == 1,
           "a disc image's track is cut out and ready")
    shot("04c-disc-image")
    for title in ["Opening", "In Between", "Closing Time"]:
        page.locator(".track", has=page.locator(".title", has_text=title)).locator("[data-action=remove]").click()
        time.sleep(0.3)
    page.wait_for_function("() => document.querySelectorAll('.track').length === 9", timeout=10000)

    # Over capacity: audio CD vs MP3 CD
    page.click("[data-mode=mp3]")
    time.sleep(0.4)
    expect("MP3" in page.inner_text("[data-bind=cap]"), "switching to MP3 CD changes the capacity")
    page.click("[data-mode=audio]")
    time.sleep(0.4)

    # Burn with problems -> the problems screen
    page.click("[data-action=burn]")
    wait_text("didn’t download")
    shot("05-problems")
    page.click("[data-action=retry]")
    page.click("[data-action=findAnother]")
    page.locator(".problem:not(.fixed) [data-action=remove]").first.click()
    wait_text("All sorted", 40)

    # The demo drive has a music CD in it, so it asks for a blank one
    page.click("[data-action=burnWithout]")
    wait_text("Pop in a blank CD-R")
    expect("isn’t blank" in page.inner_text("[data-bind=status]").lower(), "a used disc is called out")
    shot("06-no-disc")

    # Save the disc as a CUE/BIN image instead (an audio CD's only: an MP3 CD's is the folder)
    page.click("[data-action=exportImage]")
    page.wait_for_function("() => /Saved a disc image|Preview: a disc image/.test(document.getElementById('toast').innerText)",
                           timeout=60000)
    if saved is not None:
        made = sorted(p.suffix for p in saved.iterdir())
        expect(made == [".bin", ".cue"], f"the image is a .cue and a .bin ({made})")
        cue_file = next(saved.glob("*.cue"))
        cue = cue_file.read_bytes().decode("utf-8-sig")
        expect(f'FILE "{cue_file.stem}.bin" BINARY' in cue and "TRACK 02 AUDIO" in cue and "INDEX 00 " in cue,
               "the .cue names the .bin and lists the tracks with the gaps between them")
    page.click("[data-action=backToTracks]")
    wait_text("Music URLs")
    page.click("[data-mode=mp3]")
    time.sleep(0.4)
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    expect(page.locator("[data-action=exportFolder]").count() == 1, "an MP3 CD can still be saved as a folder")
    expect(page.locator("[data-action=exportImage]").count() == 0, "but not as a disc image")
    page.click("[data-action=backToTracks]")
    wait_text("Music URLs")
    page.click("[data-mode=audio]")
    time.sleep(0.4)
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    page.wait_for_selector("text=Laser on", timeout=40000)
    time.sleep(0.5)
    shot("07-burning")
    page.click("[data-action=cancelAsk]")
    page.click("[data-action=cancelYes]")
    wait_text("Music URLs")
    toast = page.inner_text("#toast")
    expect("stopped" in toast.lower() or "cancel" in toast.lower(), "cancelling says what happened")
    page.click("[data-action=burn]")  # the last disc is ruined, so it asks for a new one
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    wait_text("is ready", 90)
    time.sleep(0.8)
    shot("08-done")
    badge = page.inner_text(".hero-text .chip")
    expect("verified" in badge.lower(), f"the done screen says the disc was checked ({badge})")
    drag_disc("[data-spin=done]")
    pictures = page.evaluate("() => [...document.querySelectorAll('[data-spin=done] .collage .q')]"
                             ".map(q => getComputedStyle(q).backgroundImage)")
    expect(pictures and all(p.startswith("url(") for p in pictures),
           f"the Done screen's cover is made from the songs' pictures ({[p[:40] for p in pictures]})")

    # Save the cover, and print a case insert with it
    page.click("[data-action=saveCover]")
    time.sleep(0.8)
    expect("cover" in page.inner_text("#toast"), "saving the cover says what happened")
    if python:
        covers = list(saved.glob("*cover.png"))
        expect(len(covers) == 1 and covers[0].read_bytes().startswith(b"\x89PNG"), f"the cover is saved as a picture ({covers})")
    page.click("[data-action=printInsert]")
    time.sleep(0.8)
    expect("insert" in page.inner_text("#toast"), "printing a case insert says what happened")
    if python:
        expect(len(OPENED) == 1 and OPENED[0].endswith(".html"), f"the insert opens in the web browser ({OPENED})")
        text = Path(url2pathname(urlparse(OPENED[0]).path)).read_text(encoding="utf-8") if OPENED else ""
        expect("&lt;b&gt;bold&lt;/b&gt;" in text and "data:image/png;base64,iVBOR" in text,
               "the insert has the cover, and shows names as text")
    page.click("text=Back to library")
    wait_text("Previously burnt")
    expect(page.locator(".disc-card").count() == 5, "the new disc is on the shelf")

    # Edit the disc that's still in the drive
    page.click("[data-action=editDisc]")
    wait_text("Edit disc", 30)
    expect("Road trip" in page.inner_text("[data-region=origin]"), "the disc is recognised from the library")
    page.wait_for_function("() => !document.body.innerText.match(/Copying from CD|Waiting to copy/)", timeout=60000)
    shot("09-edit-disc")
    count = page.locator(".track").count()
    expect(count == 8, f"editing reads back every track ({count})")
    page.locator(".track [data-action=remove]").first.click()
    time.sleep(0.4)
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    wait_text("is ready", 90)

    # Two more copies, one after the other
    page.click("[data-action=burnMore][data-count='2']")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    page.wait_for_function("() => document.body.innerText.includes('Copy 1 of 2')", timeout=40000)
    wait_text("Pop in the next blank CD-R", 90)
    expect("copy 2 of 2" in page.inner_text("[data-bind=lede]"), "it asks for the disc for copy 2")
    expect("Copy 2 of 2 next" in page.text_content("[data-bind=status]"), "the chip says which copy is next")
    shot("10-next-copy")
    page.click("[data-action=continueBurn]")
    wait_text("is ready", 90)
    stats = page.inner_text(".hero-text .lede")
    expect(stats.startswith("2 copies of"), f"the done screen counts the copies ({stats})")
    page.click("text=Back to library")
    wait_text("Previously burnt")

    # Settings, then a failed burn
    page.click("[data-nav=settings]")
    wait_text("Demo engine")
    page.click("[data-bind=\"pick_accent__#D6246E\"]")
    page.locator("label.switch-row:has-text('Make burns fail') input").check()
    expect(page.locator("label.switch-row:has-text('Disc spin sound') input").is_checked(), "the disc spin sound is on to start with")
    names = page.locator("label.switch-row:has-text('Write song names onto the disc') input")
    expect(names.is_checked() and names.is_enabled(), "song names (CD-Text) are on, where the burner can write them")
    names.uncheck()
    time.sleep(0.4)
    expect(not names.is_checked(), "song names can be turned off")
    names.check()
    time.sleep(0.4)
    shot("11-settings")
    page.click("[data-nav=library]")

    # Rename a library disc, think about removing it, then remove it
    wait_text("Previously burnt")
    cards = page.locator(".disc-card").count()
    oldest = page.locator(".disc-slot").last
    oldest.hover()
    oldest.locator("[data-action=renameLibrary]").click()
    page.fill("[data-input=libraryName]", "Renamed <i>mix</i>")
    page.press("[data-input=libraryName]", "Enter")
    page.wait_for_function("() => [...document.querySelectorAll('.disc-card .name')]"
                           ".some(e => e.textContent === 'Renamed <i>mix</i>')", timeout=5000)
    expect(page.locator(".disc-card i").count() == 0, "a disc's new name is shown as text, not HTML")
    oldest.hover()
    oldest.locator("[data-action=removeLibrary]").click()
    page.click("[data-action=removeLibraryNo]")
    expect(page.locator(".disc-card").count() == cards, "keeping a disc leaves it on the shelf")
    oldest.hover()
    oldest.locator("[data-action=removeLibrary]").click()
    page.click("[data-action=removeLibraryYes]")
    page.wait_for_function(f"() => document.querySelectorAll('.disc-card').length === {cards - 1}", timeout=5000)

    page.locator(".disc-card").first.click()  # burn the new disc again from the library
    wait_text("Music URLs")
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    wait_text("That disc didn’t make it", 90)
    time.sleep(0.6)
    shot("12-burn-failed")
    page.click("summary:has-text('Technical details')")
    expect("song names" in page.inner_text("details"), "it says the details include song names")
    page.click("[data-action=copyLog]")
    page.wait_for_function("() => navigator.clipboard.readText().then(t => t.includes('== Failed'))", timeout=5000)
    copied = page.evaluate("navigator.clipboard.readText()")
    expect("Errno: 5" in copied and "tracks:" in copied, "Copy details copies the burn's log")
    page.click("[data-action=retryBurn]")
    wait_text("Pop in a blank CD-R")

    # A disc that burns but doesn't read back
    page.click("[data-nav=settings]")
    wait_text("Demo engine")
    page.locator("label.switch-row:has-text('Make burns fail') input").uncheck()
    page.locator("label.switch-row:has-text('Make checks fail') input").check()
    expect("macOS" not in page.inner_text("label.switch-row:has-text('Check the disc after burning')"),
           "checking the disc isn't described as a Mac thing")
    time.sleep(0.4)
    page.click("[data-nav=burn]")  # leaving dismissed "Pop in a blank CD-R", so press Burn again
    wait_text("Music URLs")
    line = page.inner_text("[data-region=driveSpeed]")
    expect("Burns at 8× (the last burn at 16× failed)" in line, f"the burner remembers the speed that failed ({line})")
    page.click("[data-action=changeSpeed]")
    page.select_option("#drive-speed", "16")
    page.wait_for_function("() => document.querySelector('[data-region=driveSpeed]').innerText"
                           ".includes('Burns at 16×, as you chose')", timeout=5000)
    shot("13-burner-speed")
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    page.wait_for_function("() => /Laser on · 16×|Checking the disc/.test(document.body.innerText)", timeout=90000)
    expect("Laser on · 8×" not in page.inner_text("body"), "the burn uses the speed picked for the drive")
    wait_text("Checking the disc", 90)
    expect("Check" in page.inner_text("[data-region=steps]"), "the steps include the check")
    wait_text("doesn’t read back properly", 60)
    time.sleep(0.6)
    shot("14-check-failed")
    expect("Track 2 wouldn’t read back" in page.inner_text("body"), "the check says which track")
    page.click("[data-action=retrySlow]")
    wait_text("Pop in a blank CD-R")

    # Two copies that both fail: skip the first, stop after the second
    page.click("[data-nav=settings]")
    wait_text("Demo engine")
    page.locator("label.switch-row:has-text('Make checks fail') input").uncheck()
    page.locator("label.switch-row:has-text('Make burns fail') input").check()
    time.sleep(0.4)
    page.click("[data-nav=burn]")
    wait_text("Music URLs")
    page.select_option("#copies", "2")
    page.wait_for_function("() => document.querySelector('[data-bind=burnLabel]').textContent === 'Burn 2 CDs'", timeout=5000)
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    wait_text("That disc didn’t make it", 90)
    expect("Copy 1 of 2" in page.text_content(".chip.bad"), "the failure says which copy")
    shot("15-copy-failed")
    page.click("[data-action=skipCopy]")
    wait_text("Pop in the next blank CD-R")
    lede = page.inner_text("[data-bind=lede]")
    expect(lede.startswith("Put in a blank disc for copy 2 of 2."), f"with none done yet, it just asks for the next disc ({lede})")
    expect(page.inner_text("[data-action=stopCopies]") == "Stop the copies", "stopping isn't 'at 0 copies'")
    page.click("[data-action=continueBurn]")
    page.wait_for_function("() => (document.querySelector('.chip.bad') || {}).textContent?.includes('Copy 2 of 2')", timeout=90000)
    page.click("[data-action=stopCopies]")
    wait_text("Music URLs")
    page.wait_for_function("() => document.getElementById('toast').innerText.includes('No copies were burned')", timeout=5000)

    # A blank disc too small for the music: it says so before burning
    page.click("[data-nav=settings]")
    wait_text("Demo engine")
    page.locator("label.switch-row:has-text('Make burns fail') input").uncheck()
    page.locator("label.switch-row:has-text('Blank discs are 8 cm minis') input").check()
    time.sleep(0.4)
    page.click("[data-nav=burn]")
    wait_text("Music URLs")
    page.click("[data-action=burn]")
    wait_text("Pop in a blank CD-R")
    page.click("[data-action=continueBurn]")
    page.wait_for_function("() => document.getElementById('toast').innerText.includes('holds 21:00')", timeout=30000)
    wait_text("Music URLs")
    cap = page.inner_text("[data-bind=cap]")
    expect("of 21:00 on the blank disc in the drive" in cap, f"the capacity is the disc's own ({cap})")
    expect(page.text_content("[data-bind=burnLabel]") == "Too long to burn", "a disc that's too small can't be burned")
    mode = page.text_content("[data-bind=modeAudio]")
    expect(mode == "Audio CD · 21 min", f"the audio CD button says what the disc holds ({mode})")
    mode = page.text_content("[data-bind=modeMp3]")
    expect(mode == "MP3 CD · 185 MB", f"so does the MP3 CD button ({mode})")
    page.click("[data-mode=mp3]")
    page.wait_for_function("() => document.querySelector('[data-bind=cap]').textContent.includes('MB')", timeout=5000)
    cap = page.inner_text("[data-bind=cap]")
    expect("of 185 MB on the blank disc in the drive" in cap, f"an MP3 CD has to fit the disc too ({cap})")
    page.click("[data-mode=audio]")
    page.wait_for_function("() => !document.querySelector('[data-bind=cap]').textContent.includes('MB')", timeout=5000)
    shot("16-disc-too-small")

    # Two burners: burn two copies at once, a disc in each
    page.click("[data-nav=settings]")
    wait_text("Demo engine")
    page.locator("label.switch-row:has-text('Blank discs are 8 cm minis') input").uncheck()
    page.locator("label.switch-row:has-text('Pretend there are two burners') input").check()
    time.sleep(0.4)
    page.click("[data-nav=burn]")
    wait_text("Music URLs")
    page.wait_for_function("() => document.querySelectorAll('#drive option').length === 3", timeout=10000)
    page.select_option("#drive", "all")
    page.wait_for_function("() => document.getElementById('copies').value === '2'", timeout=10000)
    expect("2 at a time" in page.inner_text("[data-region=driveSpeed]"), "it says copies burn side by side")
    page.click("[data-action=burn]")
    wait_text("Pop in blank CD-Rs")
    expect("each burner" in page.inner_text("[data-bind=lede]"), "it asks for a disc in each burner")
    page.click("[data-action=continueBurn]")
    page.wait_for_function("() => { var b = document.querySelector('[data-bind=burners]');"
                           " return b && !b.hidden && b.textContent.indexOf('D:') >= 0 && b.textContent.indexOf('E:') >= 0; }",
                           timeout=60000)
    expect("Copies 1–2 of 2" in page.inner_text("[data-bind=copyOf]"), "the burning screen says which copies")
    shot("17-two-burners")
    wait_text("is ready", 90)
    stats = page.inner_text(".hero-text .lede")
    expect(stats.startswith("2 copies of"), f"both copies are done ({stats})")

    # A disc image (.iso), from the Library: burned as it is, with the disc being made left alone
    page.click("[data-nav=library]")
    wait_text("Previously burnt")
    shelf = page.locator(".disc-card").count()
    page.click("[data-action=burnImage]")  # the picker's third pick is Linux installer.iso
    wait_text("Disc’s in, close the tray")
    expect("“Linux installer.iso” is" in page.inner_text("[data-bind=lede]") or "already has something on it" in page.inner_text("[data-bind=lede]"),
           "it asks for a blank disc for the image")
    page.click("[data-action=continueBurn]")
    page.wait_for_function("() => { var h = document.getElementById('writing-h'); return h && h.textContent === 'Disc image'; }", timeout=30000)
    expect(page.locator("[data-bind=previewRow]").is_hidden(), "there are no songs to play while an image burns")
    expect("MB" in page.inner_text("[data-bind=written]"), "an image's progress is in megabytes")
    expect("Linux installer.iso" in page.inner_text("[data-region=rows]"), "the image is what's being written")
    expect("Won’t fit" not in page.inner_text("[data-region=rows]"), "the image fits the disc it's going on")
    shot("18-disc-image-burning")
    wait_text("Linux installer.iso is ready", 60)
    stats = page.inner_text(".hero-text .lede")
    expect(stats.startswith("The disc image, burned at"), f"the Done screen says the image is burned ({stats})")
    expect(page.locator("#extras-h").count() == 0, "an image has no cover or tracklist to print")
    table = page.text_content("table.t")  # as written: the headings are shown in capitals
    expect("Size" in table and "Length" not in table and "MB" in table, f"the image's size is shown, not a length ({table})")
    page.click("[data-action=leaveImage]")
    wait_text("Previously burnt")
    expect(page.locator(".disc-card").count() == shelf, "a disc image isn't added to the library")
    expect(page.inner_text("[data-bind=heroLabel]").startswith("Back to "), "the disc being made is still there")

    # Not burning it yet: the Burn screen saves its cover, prints its insert, and keeps it for later
    burned = page.locator("[data-region=shelf] .disc-card").count()
    page.click("[data-nav=burn]")
    wait_text("Music URLs")
    page.fill("#disc-name", "For the car")
    page.press("#disc-name", "Enter")
    page.wait_for_function("() => BurnIT.snapshot().disc.name === 'For the car'", timeout=5000)
    page.click("[data-action=chooseDiscCover]")  # the picker's fourth pick is a picture
    page.wait_for_function("() => document.getElementById('toast').innerText.includes('Your picture is the disc’s cover now')",
                           timeout=5000)
    own = page.evaluate("() => getComputedStyle(document.querySelector('[data-region=later] .q.whole')).backgroundImage")
    expect(("/cover/" if python else "data:image") in own, f"the Burn screen shows your own cover ({own[:60]})")
    page.click("[data-action=saveDiscCover]")
    said = "For the car cover.png" if python else "the cover would be saved"
    page.wait_for_function("(said) => document.getElementById('toast').innerText.includes(said)", arg=said, timeout=5000)
    if python:
        expect((saved / "For the car cover.png").read_bytes().startswith(b"\x89PNG"), "the cover is saved before the disc is burned")
        middle = Ffmpeg().output(["-i", str(saved / "For the car cover.png"), "-vf", "crop=4:4:598:598", "-f", "rawvideo",
                                  "-pix_fmt", "rgb24", "-"])
        expect(middle[0] > 200 and 120 < middle[1] < 200 and middle[2] < 60, f"the saved cover is your picture ({list(middle[:3])})")
    page.click("[data-action=printDiscInsert]")
    page.wait_for_function("() => document.getElementById('toast').innerText.includes('insert')", timeout=5000)
    if python:
        expect(len(OPENED) == 2 and OPENED[-1].endswith("For%20the%20car.html"), f"so is its case insert ({OPENED})")
    page.click("[data-action=saveForLater]")
    page.wait_for_function("() => document.getElementById('toast').innerText.includes('to burn later')", timeout=5000)
    page.wait_for_function("() => document.querySelector('[data-region=later]').innerText.includes('saved in your library')", timeout=5000)
    shot("19-saved-for-later")
    page.click("[data-nav=library]")
    wait_text("Saved for later")
    shot("20-library-saved-for-later")
    expect("For the car" in page.inner_text("[data-region=savedShelf]"), "the disc waits on the shelf, not burned yet")
    expect(page.locator("[data-region=shelf] .disc-card").count() == burned, "it isn't with the discs burned")
    expect(page.locator("[data-region=savedShelf] .disc-card .q.whole").count() == 1, "it has your cover on the shelf")
    if python:  # the burned disc it was opened from keeps its own
        expect("/cover/" not in page.inner_html("[data-region=shelf]"), "the discs burned keep their covers")
    page.click("[data-region=savedShelf] .disc-card")
    page.wait_for_function("() => (document.getElementById('disc-name') || {}).value === 'For the car'", timeout=10000)
    page.click("[data-action=removeDiscCover]")  # and back to the songs' pictures
    page.wait_for_function("() => document.getElementById('toast').innerText.includes('songs’ pictures again')", timeout=5000)
    expect(page.locator("[data-action=removeDiscCover]").count() == 0, "your cover is gone")

    accent = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
    expect(accent.lower() == "#d6246e", f"the accent colour applies (got {accent})")
    safe = page.evaluate("() => { const d = document.createElement('div'); d.innerHTML = BurnIT.esc('<img src=x onerror=alert(1)>'); return d.children.length === 0; }")
    expect(safe, "escaping turns HTML into text")
    state = page.evaluate("() => document.documentElement.getAttribute('data-backend')")
    expect(state == ("pywebview" if python else "mock"), f"the page used the {state} backend")


def disc_image(folder: Path, name: str, titles: list[str]) -> Path:
    """A CUE/BIN disc image of a few 2-second tracks, each a different steady hum."""
    folder.mkdir(parents=True)
    second = 75 * 2352
    (folder / f"{name}.bin").write_bytes(b"".join((300 * (i + 1)).to_bytes(2, "little") * second for i in range(len(titles))))
    lines = [f'TITLE "{name}"', f'FILE "{name}.bin" BINARY']
    for i, title in enumerate(titles):
        lines += [f"  TRACK {i + 1:02d} AUDIO", f'    TITLE "{title}"', f"    INDEX 01 00:{2 * i:02d}:00"]
    (folder / f"{name}.cue").write_text("\n".join(lines) + "\n")
    return folder / f"{name}.cue"


OPENED: list[str] = []  # what the app opened in the web browser (a case insert): nothing really opens


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["python", "preview"], default="python")
    parser.add_argument("--chrome", help="path to a Chrome or Chromium to use")
    parser.add_argument("--shots", help="folder for screenshots")
    parser.add_argument("--pace", type=float, default=0.15, help="demo engine speed (python backend)")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    python = args.backend == "python"
    problems: list[str] = []
    burnit.controller.webbrowser.open = lambda url, *rest, **kw: OPENED.append(url) or True
    with tempfile.TemporaryDirectory() as tmp:
        app = create(data=Path(tmp), demo=True, pace=args.pace)
        if python:
            picked = [Path(tmp) / "picked" / "01 - Night Drive.mp3", Path(tmp) / "picked" / "02 - Paper Planes.flac"]
            picked[0].parent.mkdir()
            for i, f in enumerate(picked):  # two short songs for the file picker to pick
                app.controller._ffmpeg.run(["-y", "-f", "lavfi", "-i", f"sine=frequency={440 + 110 * i}:duration=3", str(f)])
            cue = disc_image(Path(tmp) / "image", "Live at Home", ["Opening", "In Between", "Closing Time"])
            saved = Path(tmp) / "saved"
            saved.mkdir()
            iso = Path(tmp) / "image" / "Linux installer.iso"
            with open(iso, "wb") as f:  # a 5-minute data CD's worth, ISO 9660 by its header
                f.seek(16 * 2048 + 1)
                f.write(b"CD001")
                f.truncate(5 * 60 * 75 * 2048)
            cover = Path(tmp) / "picked" / "Holiday.png"  # a picture for your own cover
            app.controller._ffmpeg.run(["-y", "-f", "lavfi", "-i", "color=c=orange:s=900x600", "-frames:v", "1", str(cover)])
            Shim(app, [picked, [cue], [iso], [cover]], saved)
        url = app.server.url + "/index.html" + ("#app" if python else "")
        shots = Path(args.shots) if args.shots else None
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            launch = {"args": ["--disable-background-networking", "--disable-sync", "--no-first-run",
                               "--disable-component-update", "--disable-default-apps", "--autoplay-policy=no-user-gesture-required"]}
            if args.chrome:
                launch["executable_path"] = args.chrome
            browser = p.chromium.launch(**launch)
            page = browser.new_page(viewport={"width": 1280, "height": 860},
                                    permissions=["clipboard-read", "clipboard-write"])  # for Copy details
            page.on("console", lambda m: problems.append(f"console {m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
            if python:
                page.add_init_script(shim_script())
            page.goto(url)

            def shot(name: str):
                print(" ", name)
                if shots:
                    page.evaluate("window.scrollTo(0, 0)")
                    time.sleep(0.3)  # let switches and bars finish moving
                    page.screenshot(path=str(shots / f"{name}.png"), full_page=True)

            print(f"Clicking through with the {args.backend} backend")
            try:
                click_through(page, shot, problems, python, saved if python else None)
            except Exception as e:
                problems.append(f"stopped: {e}")
                if shots:
                    page.screenshot(path=str(shots / "error.png"), full_page=True)
            browser.close()
        app.controller.shutdown()
        app.server.stop()

    if problems:
        print("\nProblems:")
        for item in problems:
            print(" -", item)
        return 1
    print("\nAll screens worked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
