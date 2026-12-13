# BurnIT

## What it does

- **A record of every burn.** Each burn writes down what the drive and the burning tool said,
  in the `logs` folder inside BurnIT's data folder (the newest 20 are kept). When a burn fails,
  **Copy details** on its screen copies that record, to send to someone who's helping. It
  includes your song names.
- **A check after every burn.** With *Check the disc after burning* on, BurnIT reads the disc
  back before ejecting it: the track list and a couple of seconds at the start, middle and end of
  every track (for an MP3 CD, the files and their sizes). It takes about a minute. On a Mac,
  `drutil` checks as it burns; on Linux it needs `cdparanoia` (and `isoinfo`, from
  genisoimage, for MP3 CDs), and says so if they're missing. If the disc doesn't read back
  properly, you're told which track, with a one-click **Try again at 8×**. The Done screen
  only says *verified* when a check really ran.
- **Each burner remembers its speed.** After a burn fails, that drive starts one step slower
  next time (full speed, 24×, 16×, then 8×); a burn that works keeps its speed. The Burn screen
  says what it'll use and why, for example "Burns at 8× (the last burn at 16× failed)", and
  **Change** picks another. On Linux, where `wodim` says who made the blank disc, speeds are
  also kept for each maker's discs. The speed in Settings is where a new drive starts. The
  record is `drive-speeds.json` in BurnIT's data folder.
- **Several copies in a row.** Pick how many copies (1 to 10) next to the Burn button, or
  **Burn another copy** (or 2, 3 or 5 more) on the Done screen. The music is converted once
  for all of them. After each copy the disc comes out and BurnIT asks for the next blank one;
  with *Start as soon as a disc goes in* on, it carries straight on. The Burning screen says
  which copy it's on. If a copy fails, you choose whether to try it again, skip it or stop, and
  cancelling stops the copies that haven't started. The computer stays awake for the whole run.
- **The blank disc's real size.** Once a blank disc is in the drive, BurnIT reads how much it
  holds (from `wodim -atip` on Linux, `drutil status` on macOS and IMAPI2 on Windows), so 90-
  and 99-minute discs show their real size. The 74/80-minute setting is only used until then.
  If the music won't fit on the disc that went in, BurnIT says so before burning, as it does
  when the disc is overfilled.
- **Save a disc as an image.** Next to **Save as a CD-ready folder**, **Save as disc image**
  writes the audio CD as a CUE/BIN pair where you pick, to burn later with any burning program
  that takes cue sheets. The `.bin` holds the tracks as raw CD audio with the 2-second gaps
  between them, and the `.cue` beside it lists each track with its title and artist.
  MP3 CDs don't have this button: their folder is already everything on the disc.
- **Song names on the disc (CD-Text).** With *Write song names onto the disc* on, an audio CD
  gets the disc's name and each song's title and artist, for car stereos and players that show
  what's playing. On Linux, `wodim` writes them (the burn is then disc-at-once, with the same
  2-second gaps). Accents outside Latin-1 are dropped, as CD-Text can't hold them, and names
  are shortened alike if they wouldn't all fit. The Mac's `drutil` and Windows' IMAPI2 can't
  write CD-Text, so there the switch says so and stays off.
- **Burn on two burners at once.** The Burner list on the Burn screen now picks which burner to
  use, and with two or more connected it offers *Every burner at once*. Then copies burn side by
  side, a disc in each burner: BurnIT waits for a blank disc in each one it needs (or press
  **Disc's in** to go with what's there). The Burning screen follows the slowest and lists each
  burner's progress. Each burner keeps its own speed, and if one fails, you choose what to do
  about its copy while the others' copies count.
- **Burn a disc image's songs.** **Add files** (or dropping files on the window) also takes a
  `.cue` sheet: its music tracks come in as songs, each with its title and artist from the sheet
  and cut out of the `.bin` (or the WAV, FLAC or MP3 files) it names. They can be reordered,
  mixed with other songs and burned like any others. A new disc takes the sheet's title as its
  name. A data track on the image is left out, and BurnIT says so.
- **Burn an .iso disc image.** On the Library screen, **Burn a disc image** burns an `.iso`
  onto a CD as it is, as a data disc. It asks for a blank disc, makes copies and burns on every
  burner at once like any other burn, and says first if the image is bigger than the disc in
  the drive (or than any CD: DVD images need a DVD burning program). Nothing is converted, the
  disc you're making on the Burn screen stays as it was, and images aren't added to the library.
  BurnIT only reads back music CDs, so an image is checked only on a Mac, where `drutil` checks
  as it burns.
- **The disc plays like a CD player.** On the Burn screen, a song's play button plays the disc
  from that song, and on through the songs after it, and the list shows which one is playing
  (press it again to pause). Clicking the disc plays the song where you clicked. Holding the disc
  and dragging it scratches back and forth from wherever the music is, not from where your hand
  landed, so grabbing it by the middle scratches the music too rather than making the empty spin
  sound. A song that won't fit on the disc still plays on its own.
- **Save the cover, and print a case insert.** On the Done screen, **Save the cover** saves the
  disc's cover as a PNG picture where you pick. **Print a case insert** opens a page in your web
  browser and asks to print it: the cover with the disc's name on it for the front of a jewel
  case, and the tracklist with the name on both spines for the back. Print it at actual size,
  cut along the dotted lines and fold at the dashed ones. A copy stays in the `inserts` folder
  inside BurnIT's data folder.
