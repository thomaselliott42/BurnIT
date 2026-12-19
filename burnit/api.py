"""Everything the window is allowed to ask Python to do.

pywebview turns every public method here into pywebview.api.<name>() in JavaScript,
and each call runs on its own thread. Keep it that way:
  * Only methods are public. Anything stored on the object starts with an underscore,
    otherwise pywebview would expose it (and everything inside it) to the page too.
  * Treat every argument as untrusted: coerce it to the type you expect.
  * Keep commands narrow ("remove track t7"), never "delete this path".
"""

from __future__ import annotations

from typing import Any

from .controller import CUE_SHEETS, MUSIC_FILES, Controller

# What the file picker offers: music files and disc images first, anything as a way out.
FILE_TYPES = ("Music files and disc images (" + ";".join(f"*{ext}" for ext in sorted(MUSIC_FILES | CUE_SHEETS)) + ")",
              "All files (*.*)")
IMAGE_TYPES = ("Disc image (*.cue)",)
ISO_TYPES = ("Disc image (*.iso)",)
COVER_TYPES = ("PNG image (*.png)",)
PICTURE_TYPES = ("Pictures (*.jpg;*.jpeg;*.png;*.webp;*.gif;*.bmp)", "All files (*.*)")
COVER_OF = ("done", "disc")  # a cover for the Done screen's disc, or for the one being made on the Burn screen
NO_SUCH_DISC = {"ok": False, "message": "BurnIT doesn’t know which disc that cover is for."}


def _text(value: Any, limit: int = 2000) -> str:
    return str(value if value is not None else "")[:limit]


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class Api:
    def __init__(self, controller: Controller):
        self._controller = controller
        self._window = None

    def _attach(self, window) -> None:
        self._window = window

    # The window was hidden or shown again (the page's visibilitychange)
    def window_visible(self, visible: Any) -> dict:
        self._controller.set_visible(bool(visible))
        return {"ok": True}

    # The whole state, for when the page first loads.
    def get_state(self) -> dict:
        return self._controller.snapshot()

    # Links and tracks
    def add_link(self, url: Any) -> dict:
        return self._controller.add_link(_text(url))

    def choose_files(self) -> dict:
        """Music files from this computer, picked in the system's own file picker. The page never
        names a path itself: only what the person picks there gets read."""
        window = self._window
        if window is None:
            return {"ok": False, "message": "The file picker isn’t available here."}
        try:
            import webview

            chosen = window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=FILE_TYPES)
        except Exception:
            return {"ok": False, "message": "Couldn’t open the file picker."}
        if not chosen:
            return {"ok": True, "added": 0}  # cancelled
        return self._controller.add_files([str(p) for p in chosen])

    def remove_track(self, track_id: Any) -> dict:
        return self._controller.remove_track(_text(track_id, 40))

    def move_track(self, track_id: Any, to_index: Any) -> dict:
        return self._controller.move_track(_text(track_id, 40), _int(to_index))

    def retry_track(self, track_id: Any) -> dict:
        return self._controller.retry_track(_text(track_id, 40))

    def find_another(self, track_id: Any) -> dict:
        return self._controller.find_another(_text(track_id, 40))

    def rename_track(self, track_id: Any, title: Any) -> dict:
        return self._controller.rename_track(_text(track_id, 40), _text(title, 300))

    def open_source(self, track_id: Any) -> dict:
        return self._controller.open_source(_text(track_id, 40))

    def show_problems(self) -> dict:
        return self._controller.show_problems()

    # The disc
    def set_mode(self, mode: Any) -> dict:
        return self._controller.set_mode(_text(mode, 10))

    def rename_disc(self, name: Any) -> dict:
        return self._controller.rename_disc(_text(name, 200))

    def new_disc(self) -> dict:
        return self._controller.new_disc()

    def open_disc(self, disc_id: Any) -> dict:
        return self._controller.open_disc(_text(disc_id, 40))

    def edit_disc(self) -> dict:
        return self._controller.edit_disc()

    # The library
    def rename_library_disc(self, disc_id: Any, name: Any) -> dict:
        return self._controller.rename_library_disc(_text(disc_id, 40), _text(name, 200))

    def remove_library_disc(self, disc_id: Any) -> dict:
        return self._controller.remove_library_disc(_text(disc_id, 40))

    # Burning
    def start_burn(self, skip_failed: Any = False) -> dict:
        return self._controller.start_burn(skip_failed is True)

    def continue_burn(self) -> dict:
        return self._controller.continue_burn()

    def choose_drive(self, choice: Any) -> dict:
        """The burner to burn on: a drive's id from the list, or "all" for every burner at once."""
        return self._controller.choose_drive(_text(choice, 200))

    def set_copies(self, count: Any) -> dict:
        """How many copies the next burn makes, 1 to 10."""
        return self._controller.set_copies(_int(count))

    def burn_more(self, count: Any) -> dict:
        """From the Done screen: burn the same disc again, 1 to 10 more times."""
        return self._controller.burn_more(_int(count))

    def skip_copy(self) -> dict:
        return self._controller.skip_copy()

    def stop_copies(self) -> dict:
        return self._controller.stop_copies()

    def erase_and_burn(self) -> dict:
        return self._controller.erase_and_burn()

    def refresh_drives(self) -> dict:
        return self._controller.refresh_drives()

    def retry_burn(self, speed: Any = "8") -> dict:
        return self._controller.retry_burn(_text(speed, 4))

    def set_drive_speed(self, speed: Any) -> dict:
        """The burn speed for the burner (and the kind of disc in it): max, 24, 16 or 8."""
        return self._controller.set_drive_speed(_text(speed, 4))

    def cancel_burn(self) -> dict:
        return self._controller.cancel_burn()

    def burn_log(self) -> dict:
        return self._controller.burn_log()

    def dismiss(self) -> dict:
        return self._controller.dismiss()

    def export_folder(self) -> dict:
        folder = self._choose_folder()
        if not folder:
            return {"ok": False, "message": ""}  # the user closed the picker
        return self._controller.export_folder(folder)

    def export_image(self) -> dict:
        """The disc as a CUE/BIN image, saved where the person picks in the system's own save
        dialog. The page never names a path itself."""
        check = self._controller.image_name()
        if not check["ok"]:
            return check
        picked, answer = self._pick_one(save_as=check["file_name"], file_types=IMAGE_TYPES)
        return self._controller.export_image(picked) if picked else answer

    def save_cover(self, png: Any, which: Any = "done") -> dict:
        """A disc's cover, drawn by the page as a PNG, saved where the person picks in the system's
        own save dialog. which: the Done screen's disc ("done"), or the one being made ("disc")."""
        if which not in COVER_OF:
            return NO_SUCH_DISC
        check = self._controller.cover_name(which)
        if not check["ok"]:
            return check
        picked, answer = self._pick_one(save_as=check["file_name"], file_types=COVER_TYPES)
        return self._controller.save_cover(picked, png if isinstance(png, str) else "", which) if picked else answer

    def print_insert(self, png: Any, which: Any = "done") -> dict:
        """A case insert for a disc (as save_cover's which), with the cover the page drew, to print."""
        if which not in COVER_OF:
            return NO_SUCH_DISC
        return self._controller.print_insert(png if isinstance(png, str) else "", which)

    def choose_cover(self, which: Any = "disc") -> dict:
        """A picture of the person's own as a disc's cover (as save_cover's which), picked in the
        system's own file picker. The page never names a path itself."""
        if which not in COVER_OF:
            return NO_SUCH_DISC
        check = self._controller.cover_check(which)
        if not check["ok"]:
            return check
        picked, answer = self._pick_one(file_types=PICTURE_TYPES)
        return self._controller.set_cover(picked, which) if picked else answer

    def remove_cover(self, which: Any = "disc") -> dict:
        """Back to the cover made from the songs' pictures."""
        if which not in COVER_OF:
            return NO_SUCH_DISC
        return self._controller.remove_cover(which)

    def save_disc(self) -> dict:
        """Keep the disc being made in the library, to burn later."""
        return self._controller.save_disc()

    def burn_image(self) -> dict:
        """Burn an .iso disc image as it is, picked in the system's own file dialog."""
        picked, answer = self._pick_one(file_types=ISO_TYPES)
        return self._controller.burn_image(picked) if picked else answer

    # Setup, engine and settings
    def finish_setup(self) -> dict:
        return self._controller.finish_setup()

    def update_engine(self) -> dict:
        return self._controller.update_engine()

    def save_setting(self, key: Any, value: Any) -> dict:
        if not isinstance(value, (bool, int, str)):
            return {"ok": False, "message": "That setting value isn't allowed."}
        return self._controller.save_setting(_text(key, 40), value)

    def open_data_folder(self) -> dict:
        return self._controller.open_data_folder()

    def clear_cache(self) -> dict:
        return self._controller.clear_cache()

    def _pick_one(self, file_types: tuple, save_as: str = "") -> tuple[str, dict]:
        """One file, picked in the system's own dialog: a save dialog suggesting save_as, or an
        open one. Returns (its path, {}), or ("", what to answer): no dialog here, or closed."""
        what = "save dialog" if save_as else "file picker"
        if self._window is None:
            return "", {"ok": False, "message": f"The {what} isn’t available here."}
        try:
            import webview  # imported here so the tests don't need a GUI

            if save_as:
                picked = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=save_as,
                                                         file_types=file_types)
            else:
                picked = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                         file_types=file_types)
        except Exception:
            return "", {"ok": False, "message": f"Couldn’t open the {what}."}
        if isinstance(picked, (list, tuple)):
            picked = picked[0] if picked else None
        if not picked:
            return "", {"ok": False, "message": ""}  # the person closed the dialog
        return str(picked), {}

    def _choose_folder(self) -> str:
        if self._window is None:
            return ""
        import webview  # imported here so the tests don't need a GUI

        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return ""
        return str(picked[0] if isinstance(picked, (list, tuple)) else picked)
