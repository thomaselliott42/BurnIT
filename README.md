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
