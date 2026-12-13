from burnit.cdtext import MAX_PACKS, disc_performer, fit, inf_file, latin1, packs


def test_names_become_latin1_as_closely_as_they_can():
    assert latin1("Café – “Live” …") == 'Café - "Live" ...'
    assert latin1("Đorđe Balašević") == "Dorde Balasevic"  # no Latin-1 letter: the accent goes
    assert latin1("Sigur Rós 🎵 ") == "Sigur Rós"
    assert latin1("東京 Tokyo") == "Tokyo"
    assert latin1("two\nlines\ttab") == "two lines tab"


def test_the_disc_performer_is_the_one_artist_or_various():
    assert disc_performer(["Ada", " Ada ", ""]) == "Ada"
    assert disc_performer(["Ada", "Bo"]) == "Various Artists"
    assert disc_performer([]) == "" and disc_performer(["", " "]) == ""


def test_names_that_dont_all_fit_are_shortened_alike():
    short = fit("Road trip", "Various Artists", [("One", "Ada"), ("Two", "Bo")])
    assert short == ("Road trip", "Various Artists", [("One", "Ada"), ("Two", "Bo")])
    long = [("A very long song title that goes on and on " * 3, "An artist with a long name " * 3)] * 99
    title, artist, names = fit("Disc " * 40, "Someone " * 20, long)
    assert len(names) == 99
    assert packs([title] + [t for t, _ in names]) + packs([artist] + [a for _, a in names]) <= MAX_PACKS
    assert all(len(t) == len(names[0][0]) for t, _ in names)  # every one cut alike


def test_an_inf_file_is_what_wodim_reads():
    text = inf_file("Road trip", "Various Artists", "Don't stop", "Bo", 2, 2352 * 300 + 40).decode("latin-1")
    lines = text.splitlines()
    assert "Albumtitle=\t'Road trip'" in lines
    assert "Albumperformer=\t'Various Artists'" in lines
    assert "Tracktitle=\t'Don't stop'" in lines  # wodim keeps everything up to the last quote
    assert "Performer=\t'Bo'" in lines
    assert "Tracknumber=\t2" in lines
    assert "Tracklength=\t300, 10" in lines  # whole sectors, then the samples left over (4 bytes each)
    assert not any(line.startswith(("Index0", "Trackstart")) for line in lines)  # so the 2-second gaps stay
    assert inf_file("Café", "", "Ünder", "", 1, 0).decode("latin-1").count("Café") == 1  # written as Latin-1
