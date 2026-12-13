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
