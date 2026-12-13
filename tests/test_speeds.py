"""The speed each drive burns at, remembered between burns."""

import json

from burnit.speeds import KEEP_DRIVES, DriveSpeeds, slower


def test_a_failure_steps_down_and_passes_over_speeds_that_failed_before():
    assert [slower(s) for s in ("max", "24", "16", "8")] == ["24", "16", "8", "8"]
    assert slower("max", {"24", "16"}) == "8"
    assert slower("24", {"16", "8"}) == "8"  # 8x is as slow as it goes


def test_speeds_are_kept_by_drive_and_by_disc_maker(tmp_path):
    path = tmp_path / "drive-speeds.json"
    speeds = DriveSpeeds(path)
    assert speeds.advice("Drive A", "", "24") == {"speed": "24", "why": "settings", "failed": "", "maker": ""}
    speeds.failed("Drive A", "Cheap Discs", "24")
    assert speeds.advice("Drive A", "Cheap Discs", "24") == {"speed": "16", "why": "failed", "failed": "24",
                                                             "maker": "Cheap Discs"}
    # A new maker's discs start from what the drive last did; another drive is untouched.
    assert speeds.advice("Drive A", "Good Discs", "24")["speed"] == "16"
    assert speeds.advice("Drive B", "", "24")["why"] == "settings"
    speeds.worked("Drive A", "Good Discs", "16")
    speeds.choose("Drive A", "Good Discs", "24", "24")
    assert speeds.advice("Drive A", "Good Discs", "24") == {"speed": "24", "why": "chosen", "failed": "", "maker": "Good Discs"}
    assert speeds.advice("Drive A", "Cheap Discs", "24")["speed"] == "16"
    speeds.choose("Drive A", "Cheap Discs", "16", "24")  # what it'd use anyway: the reason stays
    assert speeds.advice("Drive A", "Cheap Discs", "24")["why"] == "failed"

    speeds.choose("Drive A", "", "8", "24")  # picked with no blank disc in: for every disc
    assert [speeds.advice("Drive A", m, "24")["speed"] for m in ("", "Cheap Discs", "Good Discs")] == ["8", "8", "8"]
    speeds.choose("Drive A", "Good Discs", "24", "24")
    speeds.failed("Drive A", "Cheap Discs", "8")

    again = DriveSpeeds(path)
    assert again.advice("Drive A", "Cheap Discs", "24") == {"speed": "8", "why": "failed", "failed": "8",
                                                            "maker": "Cheap Discs"}
    assert again.advice("Drive A", "Good Discs", "24")["speed"] == "24"


def test_a_damaged_or_odd_file_is_ignored_and_only_recent_drives_are_kept(tmp_path):
    path = tmp_path / "drive-speeds.json"
    path.write_text(json.dumps({"drives": {"A": {"speed": "99", "why": "worked"}, "B": "x",
                                           "C": {"speed": "8", "why": "worked", "makers": {"M": {"speed": "7"}}}}}))
    speeds = DriveSpeeds(path)
    assert speeds.advice("A", "", "16")["why"] == "settings"
    assert speeds.advice("C", "M", "16") == {"speed": "8", "why": "worked", "failed": "", "maker": ""}
    for n in range(KEEP_DRIVES + 5):
        speeds.worked(f"Drive {n}", "", "16")
    drives = json.loads(path.read_text())["drives"]
    assert len(drives) == KEEP_DRIVES and "Drive 0" not in drives and f"Drive {KEEP_DRIVES + 4}" in drives
    DriveSpeeds(None).worked("D", "", "8")  # no data folder: kept for this run only
