<p align="center">
  <img src="packaging/icon-512.png" width="112" alt="BurnIT icon">
</p>

<h1 align="center">BurnIT</h1>

<p align="center">
  <strong>Paste YouTube links or use local files, watch a CD fill up, burn it.</strong><br>
  A desktop app for Windows, macOS and Linux.
</p>

<p align="center">
  <a href="https://github.com/thomaselliott42/BurnIT/releases/latest"><img alt="Latest version" src="https://img.shields.io/github/v/release/thomaselliott42/BurnIT?label=latest&color=2d4bff"></a>
  <a href="https://github.com/thomaselliott42/BurnIT/actions/workflows/build.yml"><img alt="Build status" src="https://github.com/thomaselliott42/BurnIT/actions/workflows/build.yml/badge.svg"></a>
</p>


## Download

Pick the one for your computer. These links always download the newest version.

| Your computer | Download |
|---|---|
| **Windows** 10 or 11 | [BurnIT-windows-x64.zip](https://github.com/thomaselliott42/BurnIT/releases/latest/download/BurnIT-windows-x64.zip) |
| **Mac** with an Apple chip (M1 or newer) | [BurnIT-macOS-arm64.zip](https://github.com/thomaselliott42/BurnIT/releases/latest/download/BurnIT-macOS-arm64.zip) |
| **Mac** with an Intel chip | [BurnIT-macOS-x86_64.zip](https://github.com/thomaselliott42/BurnIT/releases/latest/download/BurnIT-macOS-x86_64.zip) |
| **Linux**, 64-bit (Ubuntu 24.04 or newer) | [BurnIT-linux-x86_64.tar.gz](https://github.com/thomaselliott42/BurnIT/releases/latest/download/BurnIT-linux-x86_64.tar.gz) |

Not sure which Mac you have? Open the Apple menu › About This Mac. If it says **Chip**, it's an
Apple chip. If it says **Processor**, it's Intel.

[All versions and what changed in each](https://github.com/thomaselliott42/BurnIT/releases)

You'll also need a CD or DVD writer (a cheap USB one works) and some blank CD-Rs.

### Opening it for the first time

BurnIT isn't signed with paid developer certificates yet, so your computer checks with you once.

- **Windows:** right-click the zip and choose **Extract All** (it won't run from inside the zip).
  Open the `BurnIT` folder and run `BurnIT.exe`. If you see "Windows protected your PC", click
  **More info**, then **Run anyway**.
- **Mac:** open the zip and drag **BurnIT** into Applications, then open it. macOS blocks it the
  first time. Click **Done**, open **System Settings › Privacy & Security**, scroll down and
  click **Open Anyway**. If macOS says the app is damaged, run this once in Terminal:
  `xattr -dr com.apple.quarantine /Applications/BurnIT.app`
- **Linux:** extract it with `tar -xzf BurnIT-linux-x86_64.tar.gz` and run `./BurnIT/BurnIT`.
  To burn, also install the burning tools: `sudo apt install wodim cdparanoia genisoimage`.

The first time it starts, BurnIT downloads two helper tools, yt-dlp and Deno, which takes about
a minute.

## What it does

![Burning a new CD: seven songs take up 38 minutes of the disc, with 41 minutes still free](docs/burn.png)

- **Burn a new CD.** Paste a YouTube link or a playlist link, press Ctrl+V (⌘V on a Mac) anywhere,
  or drop a link on the window. Songs already on your computer work too: click **Add files**, or
  drop music files or a whole folder onto the window. MP3, AAC, FLAC, WAV, AIFF, Ogg, Opus and
  more all work, and so do videos, using their soundtrack. The disc fills up from the centre, one
  ring per song. Faint rings aren't ready yet.
- **Audio CD or MP3 CD.** An audio CD plays anywhere and holds 80 minutes. An MP3 CD holds hours
  of music for players that support it.
- **Listen first.** Once a song is ready, click its number to hear it. For a YouTube song, the
  arrow opens the video in your browser. The pencil renames any track.
- **Scratch any disc.** Press and drag a disc to turn it by hand. The music plays at the speed you
  turn it, backwards too. Let go and it coasts to a stop. A disc whose songs aren't on your
  computer makes a DJ-booth spin sound instead. You can turn that off with **Disc spin sound** in
  Settings.
- **Discs play their music.** As the disc on the Burn and Done screens turns by itself, it plays
  its own songs. Turn this off with **Music while a disc spins** in Settings.
- **While it burns** you hear the laser, plus a few seconds of each song as the laser reaches it.
  Your computer stays awake for the whole burn, because going to sleep halfway would ruin the
  disc, and BurnIT checks with you before you close the window mid-burn.
- **Previously burnt.** Click a disc in your library to burn it again. Nothing downloads until you
  press Burn, and only songs that aren't already on your computer. The buttons in a disc's corner
  rename it or remove it from your library, and BurnIT asks before removing anything.
- **Save for later.** Not burning it yet? **Save for later** on the Burn screen keeps the disc in
  your library under **Saved for later**, and clicking it there picks up where you left off. The
  Burn and Done screens can also save the disc's cover as a picture, and print a case insert with
  the cover and tracklist for a jewel case.
- **Real covers.** A disc's cover is made from its songs' pictures: a YouTube video's thumbnail, or
  a music file's own artwork (or a cover.jpg or folder.jpg beside it). With four or more, it shows
  four. Click **Use your own cover** on the Burn or Done screen to pick a picture instead.
- **Edit a disc.** BurnIT reads the CD in your drive and copies its songs onto your computer. If
  BurnIT burnt that disc, the song names come back too. Remove, reorder or add songs, then burn
  the new version onto a blank CD-R. A used CD-RW can be wiped and reused.
- **Find another copy.** When a video won't download, BurnIT looks for the same song elsewhere on
  YouTube. It never picks a music video, a live recording, a cover, a remix or a sped-up edit. It
  tries lyric videos first, then official audio, and the length has to match.
- **Even out volume.** Quiet and loud songs are brought closer together, so you don't have to keep
  reaching for the volume knob.

## Please use it fairly

Use BurnIT for your own uploads, or for music that's Creative Commons or in the public domain.
Downloading other people's videos can break YouTube's terms and copyright law.

## For developers

### Run from source

You need Python 3.11 or newer.

```
git clone https://github.com/thomaselliott42/BurnIT
cd BurnIT
python -m pip install -r requirements.txt
python main.py --demo     # try everything with a pretend engine first
python main.py            # the real thing
```

`--demo` works without YouTube or a CD burner. Its "downloads" are little made-up tunes, nothing
is burned, and demo discs and settings are kept apart from real ones.

| System | Burning uses | Reading a disc for "Edit a disc" uses |
|---|---|---|
| Windows 10/11 | Windows' own burning service (IMAPI2) | the drive directly |
| macOS 12+ | `drutil`, built into macOS | the AIFF files macOS shows for an audio CD |
| Linux | `wodim` or `cdrecord` | `cdparanoia` |

MP3 CDs on Linux also need `genisoimage`. Settings › Download engine and burning shows anything
that's missing.

### Publish a new version

The download links at the top of this page point at the newest GitHub Release.

1. Change `__version__` in `burnit/__init__.py`, then commit and push.
2. Tag the commit with the same version and push the tag:

   ```
   git tag v0.2.1
   git push origin v0.2.1
   ```

   In GitHub Desktop: History, right-click the commit, Create Tag, then Push origin.

The [Build workflow](.github/workflows/build.yml) runs the tests, clicks through every screen in a
browser, builds all four apps and attaches them to a new release. The links above then point at
it on their own, as long as the file names stay the same. Every push also builds the apps without
making a release. You'll find those under the run's Artifacts in the Actions tab.

### Build on your own computer

PyInstaller only builds for the system it runs on.

```
bash build.sh   # macOS or Linux: dist/BurnIT-<version>-macOS-<chip>.zip or -linux-x86_64.tar.gz
build.bat       # Windows: dist\BurnIT-<version>-windows-x64.zip
```

On Ubuntu or Debian, run `sudo apt install python3-venv` first. A Mac build only runs on Macs
with the same kind of chip as the one that built it.

### Tests

```
python -m pip install -r requirements-dev.txt
python -m playwright install chromium

python -m pytest                                      # controller, engines, server
python tests/e2e/click_through.py                     # every screen, real Python backend
python tests/e2e/click_through.py --backend preview   # the same clicks against the browser preview
python tests/e2e/real_window.py                       # the actual pywebview window
python tests/e2e/real_window.py --exe dist/BurnIT/BurnIT   # a packaged build
python tests/e2e/real_download.py [youtube-link]      # real yt-dlp + Deno, fetched like the app does
```

To look at the screens in a normal browser without Python, run `python -m http.server` inside
`ui/` and open http://localhost:8000. A pretend backend takes over there.

### How it fits together

```
ui/ (HTML, CSS, JS)  ──commands──▶  burnit/api.py ─▶ burnit/controller.py ─▶ burnit/engines/
   ▲                 ◀──state────  (pywebview shared state, up to 10 updates a second)
   └── page + audio from burnit/server.py on 127.0.0.1 (audio under a random token)
```

| Path | What's in it |
|---|---|
| `main.py`, `burnit/app.py` | Start the window and put the parts together |
| `burnit/controller.py` | The app's brain: tracks, downloads, copying discs, burns, screens |
| `burnit/api.py` | The short list of commands the page may call, each checking its input |
| `burnit/server.py` | The page, audio for listening, burn previews and scratching, and the pictures for covers |
| `burnit/audio.py` | ffmpeg: FLAC cache, loudness levelling, CD audio, MP3s, clips |
| `burnit/library.py` | Your previously burnt discs, kept so you can burn them again, and discs saved for later |
| `burnit/cache.py` | The downloaded audio kept on this computer, and the songs' pictures |
| `burnit/capacity.py` | Works out what fits on a disc |
| `burnit/image.py` | Disc images: saving CUE/BIN, reading .cue files, checking an .iso |
| `burnit/insert.py` | The printable case insert |
| `burnit/cdtext.py` | Song names written onto audio CDs |
| `burnit/speeds.py` | The burn speed each burner remembers |
| `burnit/burnlog.py` | A record of each burn, for Copy details |
| `burnit/drops.py` | Which dropped files the system really dropped, so the page can't make up a path |
| `burnit/procs.py` | Starting helper programs, and stopping them along with everything they started |
| `burnit/awake.py` | Keeping the computer awake while a disc burns |
| `burnit/instance.py` | Only one BurnIT at a time for each data folder |
| `burnit/paths.py` | Where BurnIT keeps its files |
| `burnit/engines/ytdlp.py` | Real downloads through yt-dlp, and its errors in plain English |
| `burnit/engines/alternatives.py` | How "Find another copy" picks a replacement |
| `burnit/engines/tools.py` | Fetching and updating yt-dlp and Deno, checked against published checksums |
| `burnit/engines/burners/` | Burning and reading discs on Windows, macOS and Linux |
| `burnit/engines/demo.py` | The pretend engine behind `--demo` |
| `ui/js/audio.js`, `spin.js` | Sound effects, previews, listening, and turnable discs |
| `ui/js/screens.js`, `app.js` | The screens, and turning clicks into commands |
| `ui/js/disc.js` | Drawing discs, their rings and their covers |
| `ui/js/mock.js` | The pretend backend for opening the screens in a browser |
| `BurnIT.spec`, `packaging/` | The PyInstaller recipe and the app icon |

Downloads are kept as they came, so nothing is converted twice, and songs copied off a CD are kept
as FLAC, which is lossless. Their loudness is measured on the way in, so "Even out volume" is a
single clean gain change at burn time, with no squashing. Turning off "Keep
downloaded audio" deletes downloads after a burn. Songs copied off a CD are always kept, because
they can't be downloaded again.

On Windows the library, settings and covers are in `AppData\Roaming\BurnIT`, and the downloaded
audio and download tools in `AppData\Local\BurnIT`, so a work PC never copies gigabytes of songs
to a server at sign-in. On macOS everything is in `~/Library/Application Support/BurnIT`, and on
Linux in `~/.local/share/BurnIT`.

### Safety choices

- Titles, channel names and disc names are always shown as text, never as HTML.
- The page loads only its own files. Its Content Security Policy blocks everything else.
- The audio server only listens on this computer, and every address needs a random token.
- The commands are specific ("remove this track") and check their inputs. None of them is
  general, like "open this path".
- Music files are only read when you drop them on the window or pick them in your system's file
  picker. The page itself can't name a path.
- yt-dlp and Deno come from their official GitHub releases. Each download is checked against its
  published SHA-256 sum before it's used.

### What's been tried

- **macOS:** running from source with real YouTube downloads, and building the app.
- **Every push:** GitHub builds all four apps, runs the automated tests on each system and clicks
  through every screen in a browser.

Not tried on a real computer with a burner yet:

- Burning on macOS with `drutil`, which doesn't document its progress output. If the progress bar
  sits still while burning, that's where to look.
- Windows burning through IMAPI2, and reading discs there. The Windows-only code has been checked
  by reading and by the tests.
- Linux burning, and reading discs with `cdparanoia`. The Linux-only code has been checked the
  same way.

## License

[MIT](LICENSE) © 2026 Thomas Elliott
