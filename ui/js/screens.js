/* The screens, from concept A ("Y2K Chrome").

   Each screen has:
     shell(state, ui)   HTML drawn once when the screen opens (inputs live here, so typing
                        isn't interrupted by updates)
     regions[name]      HTML for <... data-region="name">, redrawn when it changes
     binds[name]        small updates for <... data-bind="name">: text, value, style, etc.
   Anything that came from outside goes through esc(). */
(function (B) {
  'use strict';

  var esc = B.esc, fmt = B.fmt, I = B.icon;
  var S = B.screens = {};

  var ERROR_LABEL = {
    private: 'Private video', region: 'Not in your country', network: 'Download failed',
    unavailable: 'Unavailable', engine: 'Needs an update', disc: 'Couldn’t copy',
    file: 'Can’t read file', missing: 'File not found'
  };
  var MEDIA = { blank: 'blank CD-R', none: 'no disc', used: 'disc isn’t blank', wrong: 'not a CD' };

  function stars() {
    return B.icon.star(28, '#FF4FA3', 'left:6%;top:4%') + B.icon.star(18, '#2D4BFF', 'right:8%;top:14%') +
      B.icon.star(14, '#FF4FA3', 'right:14%;bottom:6%');
  }

  function trackNumbers(tracks) {
    var n = 0, map = {};
    tracks.forEach(function (t) { if (t.start !== null && t.start !== undefined) { n += 1; map[t.id] = n; } });
    return map;
  }

  function chipFor(t) {
    if (t.status === 'error') { return ['bad', ERROR_LABEL[t.error_kind] || 'Problem']; }
    if (!t.fits) { return ['bad', 'Won’t fit']; }
    if (t.status === 'ready') { return ['ok', 'Ready']; }
    var file = t.source === 'file';
    if (t.status === 'saved') { return ['', file ? 'Gets copied in when you burn' : 'Gets downloaded when you burn']; }
    if (t.status === 'downloading') { return ['info', (file ? 'Copying ' : 'Downloading ') + Math.round(t.progress * 100) + '%']; }
    if (t.status === 'ripping') { return ['info', 'Copying from CD ' + Math.round(t.progress * 100) + '%']; }
    if (t.status === 'queued') { return ['', t.source === 'disc' || file ? 'Waiting to copy' : 'Queued']; }
    return ['', file ? 'Reading file…' : 'Reading link…'];
  }

  /* The name of the file a track came from (source 'file'), without its folders. */
  function fileName(t, st) { return String(t.path || '').split(st && st.platform === 'win32' ? /[\\/]/ : '/').pop(); }

  function speedLabel(speed) { return speed === 'max' ? 'full speed' : speed + '×'; }
  var SPEEDS = [['max', 'Fastest the drive allows'], ['24', '24×'], ['16', '16×'], ['8', '8×']];
  function slower(speed) { var i = SPEEDS.map(function (s) { return s[0]; }).indexOf(speed); return SPEEDS[Math.min(SPEEDS.length - 1, i + 1)][0]; }

  /* The speed a burner burns at, and why, in words: "Burns at 8× (the last burn at 16× failed)". */
  function speedNote(d) {
    var a = d.speed;
    var text = 'Burns at ' + speedLabel(a.speed) + (a.maker ? ' with ' + a.maker + ' discs' : '');
    return text + ({
      settings: ', the speed in Settings',
      worked: ', which worked last time',
      failed: ' (the last burn at ' + speedLabel(a.failed) + ' failed)',
      chosen: ', as you chose'
    }[a.why] || '');
  }

  function capacityFor(mode, state) { return mode === 'mp3' ? 734003200 / 40000 : state.settings.disc_minutes * 60; }

  function capText(state) {
    var c = state.capacity, audio = c.mode === 'audio';
    var by = audio ? fmt(c.used - c.capacity) : B.mb(c.used_mb - c.capacity_mb);
    return {
      used: audio ? fmt(c.used) : B.mb(c.used_mb),
      cap: 'of ' + (audio ? fmt(c.capacity) : B.mb(c.capacity_mb)) + (c.from_disc ? ' on the blank disc in the drive' : audio ? ' on an audio CD' : ' on an MP3 CD'),
      left: c.over ? (c.too_many ? 'Over 99 tracks' : 'Over by ' + by) : (audio ? fmt(c.left) + ' left' : B.mb(c.capacity_mb - c.used_mb) + ' left'),
      tone: c.over ? 'bad' : 'info',
      overMsg: c.too_many ? 'Audio CDs hold 99 tracks at most. Remove a few, or switch to MP3 CD.'
        : c.from_disc ? 'Too long by ' + by + ' for the blank disc in the drive. Remove a track' + (audio ? ', put in a longer disc, or switch to MP3 CD.' : ' or put in a bigger disc.')
        : 'Too long by ' + by + '. Remove a track or switch to MP3 CD.',
      summary: B.plural(c.count, 'track') + ' · ' + (audio ? fmt(c.used) + ' with 2 s gaps' : B.mb(c.used_mb) + ' at 320 kbps')
    };
  }

  function chip(tone, text, extra) {
    return '<span class="chip ' + tone + (extra ? ' ' + extra : '') + '">' + text + '</span>';
  }

  function switchRow(key, title, sub) {
    return '<label class="switch-row"><span class="t"><span class="row-title">' + title + '</span><span class="row-sub">' + sub + '</span></span>' +
      '<input class="sw" type="checkbox" role="switch" data-setting="' + key + '" data-bind="set_' + key + '"></label>';
  }

  /* A track can be listened to once its audio is here. In the browser preview every ready
     track has made-up audio. */
  function audible(st, t) { return t.status === 'ready' && (t.has_audio || !st.media); }

  /* The burner picked on the Burn screen (the first, burning on every burner at once). */
  function drive(st) {
    return st.drives.filter(function (d) { return d.id === st.drive_choice; })[0] || st.drives[0] || null;
  }
  function everyBurner(st) { return st.drive_choice === 'all' && st.drives.length > 1; }

  /* "copy 3", or "copies 3–4" when a round burns several (many, or the run's round) side by side. */
  function copyWord(r, many) {
    many = Math.max(1, Math.min(many || r.round || 1, r.copies - r.copy + 1));
    return many > 1 ? 'copies ' + r.copy + '–' + (r.copy + many - 1) : 'copy ' + r.copy;
  }
  function capital(text) { return text.charAt(0).toUpperCase() + text.slice(1); }

  /* What a burn writes: the disc's tracks, or a disc image (.iso) burned as it is, shown as one
     track that fills its share of the disc. */
  function burnTracks(st) {
    if (st.image) {
      return [{ id: 'image', title: st.image.name, artist: '', duration: st.image.seconds, size: megabytes(st.image.bytes),
                start: 0, end: st.image.seconds, status: 'ready', color: 0, fits: true }];
    }
    return st.disc.tracks.filter(function (t) { return t.status !== 'error'; });
  }
  var megabytes = B.megabytes;
  /* The seconds the disc being burned is drawn against: a disc image goes onto a CD as it is, even
     with the disc being made set to MP3 CD. */
  function burnRoom(st) {
    if (!st.image) { return st.capacity.capacity; }
    var d = drive(st), holds = d && d.media === 'blank' && d.capacity ? d.capacity : st.settings.disc_minutes * 60;
    return Math.max(holds, st.image.seconds);
  }
  /* Back from a problem: to the tracks, or for a disc image, to the library it was picked from. */
  function backLink(st) {
    return st.image ? '<button class="link-back" data-action="leaveImage">' + I.left + 'Library</button>'
      : '<button class="link-back" data-action="backToTracks">' + I.left + 'Tracks</button>';
  }
  /* A burner's name in a line about several: a Mac numbers its burners 1, 2, … */
  function burnerName(id) { return /^\d+$/.test(id) ? 'burner ' + id : id; }
  /* "Your 12 tracks are", or the disc image's name: what's lined up for the disc. */
  function linedUp(st, n) {
    return st.image ? '“' + st.image.name + '” is' : 'Your ' + B.plural(n, 'track') + ' ' + (n === 1 ? 'is' : 'are');
  }

  /* Ways to keep the music without burning it. A disc image is audio only: an MP3 CD's files are the folder. */
  function saveButtons(st) {
    if (st.image) { return ''; }  // burning a disc image: there's no music to save
    return '<button class="btn-ghost" data-action="exportFolder">Save as a CD-ready folder</button>' +
      (st.disc.mode === 'mp3' ? '' : '<button class="btn-ghost" data-action="exportImage">Save as a disc image</button>');
  }

  /* Minutes on an audio CD: what the blank disc in the drive holds, or before one is in, the setting. */
  function discMinutes(st) {
    var d = drive(st);
    return d && d.media === 'blank' && d.capacity ? Math.round(d.capacity / 60) : st.settings.disc_minutes;
  }

  /* An MP3 CD's room: what the blank disc in the drive holds as files, or before one is in, 700 MB. */
  function discMegabytes(st) {
    var d = drive(st);
    return d && d.media === 'blank' && d.capacity ? megabytes(d.capacity * 75 * 2048) : '700 MB';
  }

  /* ------------------------------------------------------------------ Library */

  /* One disc on the shelf: click it to burn it (again), or rename or remove it from its corner. */
  function shelfCard(st, ui, e) {
    var id = esc(e.id), name = esc(e.name);
    var fill = Math.min(100, Math.round(100 * e.total / capacityFor(e.mode, st)));
    var spinner = '<span class="spinner" data-spin="shelf" data-grab data-id="' + id + '">' + B.disc.collage(e.colors, e.id, B.disc.pictures(e)) + '</span>';
    var when = e.burned_at ? B.date(e.burned_at) : 'saved ' + B.date(e.saved_at);  // not burned yet: saved for later
    var meta = '<span class="muted small">' + esc(B.plural(e.count, 'track') + ' · ' + fmt(e.total) + ' · ' + when) + '</span>';
    var bar = '<span class="fill-bar" aria-hidden="true"><span style="width:' + fill + '%"></span></span>';
    if (ui.renamingLib === e.id) {
      return '<div class="disc-slot"><div class="disc-card editing">' + spinner +
        '<span class="col"><input class="input title-edit" data-input="libraryName" data-id="' + id + '" value="' + name + '" maxlength="60" aria-label="Disc name" spellcheck="false">' +
        meta + '</span>' + bar + '</div></div>';
    }
    var corner = ui.removingLib === e.id
      ? '<div class="confirm disc-confirm" role="alertdialog" aria-label="Remove from your library?"><p>Remove “' + name + '” from your library?</p><div class="btn-row">' +
          '<button class="btn-ghost btn-small" data-action="removeLibraryNo">Keep it</button>' +
          '<button class="btn-ghost btn-small btn-danger" data-action="removeLibraryYes" data-id="' + id + '">Remove</button></div></div>'
      : '<div class="disc-tools">' +
          '<button class="icon-btn plain" data-action="renameLibrary" data-id="' + id + '" aria-label="Rename ' + name + '">' + I.pencil + '</button>' +
          '<button class="icon-btn plain" data-action="removeLibrary" data-id="' + id + '" aria-label="Remove ' + name + ' from your library">' + I.x + '</button></div>';
    return '<div class="disc-slot"><button class="disc-card" data-action="openDisc" data-id="' + id + '">' + spinner +
      '<span class="col"><span class="name">' + name + '</span>' + meta + '</span>' + bar + '</button>' + corner + '</div>';
  }

  S.library = {
    title: 'Library', nav: 'library',
    shell: function () {
      return '<div class="page">' +
        '<section class="card hero" aria-labelledby="hero-h">' +
          '<div class="hero-text">' +
            '<p class="chip caps pink" data-bind="driveChip"></p>' +
            '<h1 class="h1-xl" id="hero-h">Burn a new CD</h1>' +
            '<p class="lede">Paste YouTube links, watch the disc fill up, then burn it. Eighty minutes of whatever you want.</p>' +
            '<div class="choices">' +
              '<button class="btn" data-action="go" data-to="burn"><span data-bind="heroLabel"></span>' + I.right + '</button>' +
              '<button class="btn-ghost" data-action="editDisc" data-bind="editBtn">' + I.pencil + '<span data-bind="editLabel"></span></button>' +
            '</div>' +
            '<p class="muted small" data-region="heroNote"></p>' +
            '<p class="muted small">Got an .iso file? <button class="link-btn" data-action="burnImage">Burn a disc image</button> onto a CD as it is.</p>' +
          '</div>' +
          '<div class="hero-art" aria-hidden="true">' + stars() +
            '<div class="disc bright hero-disc" data-spin="hero" data-grab><div class="ring-line"></div><div class="hub"></div></div>' +
          '</div>' +
        '</section>' +
        '<div data-region="savedShelf"></div>' +
        '<section class="stack" aria-labelledby="shelf-h">' +
          '<div class="section-head"><h2 id="shelf-h">Previously burnt</h2><p class="muted small" data-bind="shelfNote"></p></div>' +
          '<div data-region="shelf"></div>' +
        '</section>' +
      '</div>';
    },
    binds: {
      driveChip: function (st) {
        var d = drive(st);
        if (!d) { return { text: 'No CD burner found' }; }
        if (d.media === 'blank') { return { text: 'Blank CD-R ready · ' + discMinutes(st) + ' min' }; }
        if (d.media === 'used') { return { text: 'There’s a CD in drive ' + d.id }; }
        if (d.media === 'wrong') { return { text: 'The disc in ' + d.id + ' isn’t a CD' }; }
        return { text: 'No disc in drive ' + d.id };
      },
      heroLabel: function (st) { return { text: st.disc.tracks.length ? 'Back to “' + st.disc.name + '”' : 'Start a new disc' }; },
      editLabel: function (st, ui) { return { text: st.reading_disc || ui.editing ? 'Reading the disc…' : 'Edit a disc' }; },
      editBtn: function (st, ui) { return { disabled: !!(st.reading_disc || ui.editing), attrs: { 'aria-busy': String(!!(st.reading_disc || ui.editing)) } }; },
      shelfNote: function (st) {
        var burned = st.library.filter(function (e) { return e.burned_at; }).length;
        return { text: burned ? B.plural(burned, 'disc') + ' · click one to burn it again, or hold and spin it' : '' };
      }
    },
    regions: {
      heroNote: function (st) {
        var note = 'Edit a disc reads the CD in your drive, so you can remove songs, add new ones and burn a fresh copy.';
        if (!st.disc.tracks.length) { return note; }
        return esc(note) + ' <button class="link-btn" data-action="newDisc">Or start a new disc</button>';
      },
      savedShelf: function (st, ui) {
        var saved = st.library.filter(function (e) { return !e.burned_at; });
        if (!saved.length) { return ''; }
        return '<section class="stack" aria-labelledby="saved-h">' +
          '<div class="section-head"><h2 id="saved-h">Saved for later</h2><p class="muted small">' +
            esc(B.plural(saved.length, 'disc') + ' not burned yet · click one to carry on with it') + '</p></div>' +
          '<div class="shelf">' + saved.map(function (e) { return shelfCard(st, ui, e); }).join('') + '</div></section>';
      },
      shelf: function (st, ui) {
        var burned = st.library.filter(function (e) { return e.burned_at; });
        if (!burned.length) {
          return '<div class="empty"><strong>Nothing burnt yet</strong><span>Discs you burn show up here, so you can make another copy later.</span></div>';
        }
        return '<div class="shelf">' + burned.map(function (e) { return shelfCard(st, ui, e); }).join('') + '</div>';
      }
    }
  };

  /* ------------------------------------------------------------------ Burn new CD */
  function trackRow(st, ui, t, i, count, numbers) {
    var c = chipFor(t);
    var error = t.status === 'error';
    var title = t.title || t.url;
    var from = t.source === 'disc' ? 'From the CD' : (t.source === 'file' ? fileName(t, st) : t.url);
    var sub = error ? t.error : (t.status === 'resolving' ? (t.source === 'file' ? fileName(t, st) : 'Reading the link…') : (t.artist || from));
    // Playing on its own, or the disc's music is on this song (see app.js: playFrom).
    var playing = ui.playing === t.id || (!!ui.discKey && ui.discKey === t.key && !!t.fits);
    var canPlay = audible(st, t);
    var badgeStyle = 'background:' + (error ? '#FFE4E6;color:#B4232F' : B.color(t.color) + (t.status === 'ready' ? '' : ';opacity:.6'));
    var bar = (t.status === 'downloading' || t.status === 'ripping')
      ? '<span class="mini-bar" aria-hidden="true"><span style="width:' + Math.round(t.progress * 100) + '%"></span></span>'
      : (playing ? '<span class="mini-bar play" aria-hidden="true"><span data-play-bar style="width:0"></span></span>' : '');
    var id = esc(t.id), name = esc(title);
    var badge = canPlay
      ? '<button class="badge play' + (playing ? ' on' : '') + '" style="' + badgeStyle + '" data-action="play" data-id="' + id + '" aria-label="' + (playing ? 'Stop ' : 'Listen to ') + name + '" aria-pressed="' + playing + '">' +
          '<span class="n">' + (numbers[t.id] || '·') + '</span>' + (playing ? I.pause : I.play) + '</button>'
      : '<span class="badge" aria-hidden="true" style="' + badgeStyle + '">' + (error ? '!' : (numbers[t.id] || '·')) + '</span>';
    var titleHtml = ui.renaming === t.id
      ? '<input class="input title-edit" data-input="trackTitle" data-id="' + id + '" value="' + name + '" maxlength="120" aria-label="Track name" spellcheck="false">'
      : '<span class="title" title="' + name + '">' + name + '</span>';
    return '<li class="track' + (t.fits ? '' : ' over') + (playing ? ' current' : '') + (ui.needleId === t.id ? ' skim' : '') + '">' + badge +
      '<span class="text">' + titleHtml + '<span class="sub">' + esc(sub) + '</span>' + bar + '</span>' +
      '<span class="time">' + (t.duration ? fmt(t.duration) : '—') + '</span>' +
      chip(c[0], esc(c[1])) +
      '<span class="tools">' +
        (error ? '<button class="btn-ghost btn-small" data-action="showProblems">Fix</button>' : '') +
        '<span class="extra">' +
          '<button class="icon-btn plain" data-action="rename" data-id="' + id + '" aria-label="Rename ' + name + '">' + I.pencil + '</button>' +
          (t.can_open ? '<button class="icon-btn plain" data-action="openSource" data-id="' + id + '" aria-label="Watch ' + name + ' on YouTube">' + I.external + '</button>' : '') +
        '</span>' +
        '<button class="icon-btn plain" data-action="move" data-id="' + id + '" data-to="' + (i - 1) + '" aria-label="Move ' + name + ' up"' + (i === 0 ? ' disabled' : '') + '>' + I.up + '</button>' +
        '<button class="icon-btn plain" data-action="move" data-id="' + id + '" data-to="' + (i + 1) + '" aria-label="Move ' + name + ' down"' + (i === count - 1 ? ' disabled' : '') + '>' + I.down + '</button>' +
        '<button class="icon-btn plain" data-action="remove" data-id="' + id + '" aria-label="Remove ' + name + '">' + I.x + '</button>' +
      '</span></li>';
  }

  S.burn = {
    title: 'Burn new CD', nav: 'burn',
    shell: function () {
      return '<div class="page">' +
        '<div class="title-row"><div class="title-block">' +
          '<button class="link-back" data-action="go" data-to="library">' + I.left + 'Library</button>' +
          '<h1 data-bind="pageTitle"></h1></div>' +
          '<div class="seg" role="group" aria-label="Disc type">' +
            '<button data-action="setMode" data-mode="audio" data-bind="modeAudio"></button>' +
            '<button data-action="setMode" data-mode="mp3" data-bind="modeMp3"></button>' +
          '</div></div>' +
        '<div data-region="origin"></div>' +
        '<div class="row">' +
          '<section class="card side" aria-label="Disc capacity">' +
            '<div class="field"><label class="label" for="disc-name">Disc name</label>' +
              '<input id="disc-name" class="input display" data-input="rename" data-bind="discName" maxlength="60" autocomplete="off" spellcheck="false"></div>' +
            '<div class="disc capacity" aria-hidden="true" data-bind="capDisc" data-spin="capacity" data-grab><div class="layer" data-bind="grooves"></div><div class="hub"></div></div>' +
            '<div class="readout"><div><span class="big-num" data-bind="used"></span><span class="muted small" data-bind="cap"></span></div>' +
              '<span class="chip big" data-bind="left"></span></div>' +
            '<div data-region="overMsg"></div>' +
            '<p class="muted small">A CD is written from the centre out, so each ring is one track. Outer rings look thinner because every lap out there holds more music. Faint rings aren’t ready yet.</p>' +
            '<p class="muted small tip" data-needle aria-live="off">' + I.disc + 'Click the disc to play the song there. Hold and drag it to scratch back and forth through what’s playing, or spin it fast to skip ahead.</p>' +
          '</section>' +
          '<section class="card grow" aria-labelledby="urls-h">' +
            '<div class="section-head"><h2 id="urls-h">Music URLs</h2><span class="muted small" data-bind="summary"></span></div>' +
            '<form class="form-row" data-form="addLink" novalidate>' +
              '<label class="sr-only" for="url">YouTube link</label>' +
              '<input id="url" name="url" class="input" type="text" inputmode="url" autocomplete="off" spellcheck="false" placeholder="Paste a YouTube link or playlist…">' +
              '<button class="btn add" type="submit">Add</button>' +
              '<button class="btn-ghost add-files" type="button" data-action="chooseFiles">' + I.folder + 'Add files</button>' +
            '</form>' +
            '<p class="error-text" role="alert" data-bind="addError"></p>' +
            '<p class="muted small">Playlist links work too, and every video becomes a track. Songs already on this computer work too: click Add files, or drop them (or a whole folder) onto this window. You can also press <span data-bind="pasteKey">Ctrl+V</span> anywhere to paste a link. Once a song is ready, click its number to listen.</p>' +
            '<ul class="tracks" data-region="tracks"></ul>' +
            '<div class="burn-bar">' +
              '<div class="field"><label class="label" for="drive">Burner</label><select id="drive" class="select" data-input="drive" data-region="drives"></select></div>' +
              '<div class="field copies"><label class="label" for="copies">Copies</label><select id="copies" class="select" data-input="copies" data-region="copyOptions"></select></div>' +
              '<button class="btn display" data-action="burn" data-bind="burnBtn">' + I.disc + '<span data-bind="burnLabel"></span></button>' +
              '<div class="drive-speed" data-region="driveSpeed"></div>' +
            '</div>' +
            '<div class="later" data-region="later"></div>' +
          '</section>' +
        '</div></div>';
    },
    binds: {
      pageTitle: function (st) { return { text: st.disc.origin ? 'Edit disc' : 'Burn new CD' }; },
      pasteKey: function (st) { return { text: st.platform === 'darwin' ? '⌘V' : 'Ctrl+V' }; },
      modeAudio: function (st) { return { text: 'Audio CD · ' + discMinutes(st) + ' min', attrs: { 'aria-pressed': String(st.disc.mode === 'audio') } }; },
      modeMp3: function (st) { return { text: 'MP3 CD · ' + discMegabytes(st), attrs: { 'aria-pressed': String(st.disc.mode === 'mp3') } }; },
      discName: function (st) { return { value: st.disc.name }; },
      capDisc: function (st) { return { toggle: { over: st.capacity.over } }; },
      grooves: function (st) {
        return { style: { background: B.disc.grooves(B.disc.segmentsFor(st.disc.tracks, { paleUnlessReady: true }), st.capacity.capacity) } };
      },
      used: function (st) { return { text: capText(st).used }; },
      cap: function (st) { return { text: capText(st).cap }; },
      left: function (st) { var c = capText(st); return { text: c.left, attrs: { class: 'chip big ' + c.tone } }; },
      summary: function (st) { return { text: capText(st).summary }; },
      addError: function (st, ui) { return { text: ui.addError || '' }; },
      burnBtn: function (st) {
        var c = st.capacity;
        return { disabled: c.over || (c.count === 0 && c.waiting === 0 && c.failed === 0) };
      },
      burnLabel: function (st) { return { text: st.capacity.over ? 'Too long to burn' : st.copies > 1 ? 'Burn ' + st.copies + ' CDs' : 'Burn CD' }; }
    },
    regions: {
      later: function (st) {
        if (!st.disc.tracks.some(function (t) { return t.status !== 'error'; })) { return ''; }
        var saved = st.library.some(function (e) { return e.id === st.disc.id && !e.burned_at; });
        var kept = st.disc.tracks.filter(function (t) { return t.status !== 'error'; });
        var cover = B.disc.collage(kept.slice(0, 4).map(function (t) { return t.color; }), st.disc.id, B.disc.pictures(st.disc));
        return '<span class="later-cover" title="' + (st.disc.cover ? 'Your own cover' : st.disc.art.length ? 'The cover, from the songs’ pictures' : 'The cover') + '">' + cover + '</span>' +
          '<span class="muted small">' + (saved ? 'It’s saved in your library for later.' : 'Not burning it yet?') + '</span>' +
          '<button class="btn-ghost btn-small" data-action="saveForLater">' + I.download + (saved ? 'Save changes' : 'Save for later') + '</button>' +
          '<button class="btn-ghost btn-small" data-action="chooseDiscCover">' + I.folder + (st.disc.cover ? 'Change the cover' : 'Use your own cover') + '</button>' +
          (st.disc.cover ? '<button class="btn-ghost btn-small" data-action="removeDiscCover">Use the songs’ pictures</button>' : '') +
          '<button class="btn-ghost btn-small" data-action="saveDiscCover">' + I.image + 'Save the cover</button>' +
          '<button class="btn-ghost btn-small" data-action="printDiscInsert">' + I.printer + 'Print a case insert</button>';
      },
      origin: function (st) {
        var o = st.disc.origin;
        if (!o) { return ''; }
        var copying = st.disc.tracks.filter(function (t) { return t.source === 'disc' && (t.status === 'ripping' || t.status === 'queued'); }).length;
        var head = o.matched ? 'This is “' + o.matched + '” from your library' : 'Read from the CD in drive ' + o.drive;
        var sub = copying
          ? 'Copying ' + B.plural(copying, 'track') + ' off the disc. Leave it in until that’s done.'
          : 'Everything’s copied. Make your changes, then swap in a blank CD-R and burn the new version.';
        if (!o.matched) { sub += ' CDs don’t store song names, so click a pencil to name a track.'; }
        return '<div class="banner info-banner"><span class="tile info" aria-hidden="true">' + I.disc + '</span>' +
          '<span class="t2"><span class="row-title" style="font-size:15px">' + esc(head) + '</span><span class="small">' + esc(sub) + '</span></span></div>';
      },
      overMsg: function (st) { return st.capacity.over ? '<p class="alert" role="status">' + esc(capText(st).overMsg) + '</p>' : ''; },
      tracks: function (st, ui) {
        var tracks = st.disc.tracks;
        if (!tracks.length) { return '<li class="empty-row">No tracks yet. Paste a YouTube link above or drop in some music files, and the disc starts filling up.</li>'; }
        var numbers = trackNumbers(tracks);
        return tracks.map(function (t, i) { return trackRow(st, ui, t, i, tracks.length, numbers); }).join('');
      },
      copyOptions: function (st) {
        var html = '';
        for (var n = 1; n <= 10; n++) { html += '<option value="' + n + '"' + (n === st.copies ? ' selected' : '') + '>' + n + '</option>'; }
        return html;
      },
      driveSpeed: function (st, ui) {
        var d = drive(st);
        if (everyBurner(st)) {
          return '<span class="muted small">Copies burn ' + st.drives.length + ' at a time, a disc in each burner. Each burner keeps its own speed.</span>';
        }
        if (!d || !d.speed) { return ''; }
        if (!ui.changingSpeed) {
          return '<span class="muted small">' + esc(speedNote(d)) + '.</span>' +
            '<button class="link-btn small" data-action="changeSpeed">Change</button>';
        }
        return '<label class="muted small" for="drive-speed">Burn speed for this drive' + (d.maker ? ' with ' + esc(d.maker) + ' discs' : '') + '</label>' +
          '<select id="drive-speed" class="select select-small" data-input="driveSpeed">' + SPEEDS.map(function (s) {
            return '<option value="' + s[0] + '"' + (s[0] === d.speed.speed ? ' selected' : '') + '>' + s[1] + '</option>';
          }).join('') + '</select>' +
          '<button class="link-btn small" data-action="keepSpeed">Keep it</button>';
      },
      drives: function (st) {
        if (!st.drives.length) { return '<option>No CD burner found</option>'; }
        var pick = everyBurner(st) ? 'all' : (drive(st) || {}).id;
        return st.drives.map(function (d) {
          return '<option value="' + esc(d.id) + '"' + (d.id === pick ? ' selected' : '') + '>' + esc(d.name + ' · ' + (MEDIA[d.media] || d.media)) + '</option>';
        }).join('') + (st.drives.length > 1
          ? '<option value="all"' + (pick === 'all' ? ' selected' : '') + '>Every burner at once (' + st.drives.length + ')</option>' : '');
      }
    }
  };

  /* ------------------------------------------------------------------ Burning */
  var STEPS = [['download', 'Download'], ['convert', 'Convert'], ['burn', 'Burn'], ['finalise', 'Finalise']];

  function burnInfo(st) {
    var b = st.burn || { step: 'download', written: 0, total: 0, percent: 0, eta: null, speed: st.settings.burn_speed, converted: 0 };
    var name = st.image ? st.image.name : st.disc.name;
    var count = burnTracks(st).length;
    var text = {
      erase: ['Wiping', 'warn', 'Wiping the CD-RW', (st.image ? 'Clearing what’s on it, so the disc image can go on.' : 'Clearing the old music off, so the new version can go on.') + ' This takes a minute or two.'],
      download: st.image ? ['Getting ready', 'info', 'Getting ready', 'Burning starts in a moment.']
        : ['Getting ready', 'info', 'Getting the tracks ready', 'A few downloads are still finishing. Burning starts as soon as they’re done.'],
      convert: ['Getting ready', 'info', 'Preparing the audio', (st.settings.level_volume ? 'Evening out the volume and t' : 'T') + 'urning the songs into CD audio: ' + (b.converted || 0) + ' of ' + count + ' done.'],
      burn: ['Laser on · ' + speedLabel(b.speed), 'pink', 'Burning “' + name + '”', 'Leave the tray shut, and don’t log off or close a laptop’s lid until it’s done. Either would ruin the disc.'],
      finalise: ['Finalising', 'pink', 'Finishing the disc', st.image ? 'Closing the disc so any computer can open it.' : 'Closing the disc so it plays in any CD player, car stereos included.'],
      verify: ['Checking', 'info', 'Checking the disc', 'Reading it back to make sure every track is there and plays. This takes about a minute.']
    }[b.step] || ['', 'info', '', ''];
    return { b: b, chip: text[0], tone: text[1], headline: text[2], subline: text[3] };
  }

  S.burning = {
    title: 'Burning', nav: 'burn',
    shell: function () {
      return '<div class="page">' +
        '<div class="title-row"><div class="title-block" style="flex:1 1 520px">' +
          '<p data-bind="chip"></p><h1 data-bind="headline"></h1><p class="copy-of" data-bind="copyOf"></p><p class="lede" data-bind="subline"></p></div>' +
          '<ol class="steps" aria-label="Burn steps" data-region="steps"></ol></div>' +
        '<div class="row">' +
          '<section class="card side" aria-label="Burn progress" style="padding:32px;gap:22px">' +
            '<div class="burn-disc" aria-hidden="true">' +
              '<div class="disc" data-spin="burning"><div class="layer" data-bind="grooves"></div><div class="hub"></div></div>' +
              '<span class="laser" data-bind="laser"></span></div>' +
            '<p class="muted small center" data-bind="laserNote"></p>' +
            '<div class="readout"><div><span class="big-num" data-bind="pct"></span><span class="muted small" data-bind="eta"></span></div>' +
              '<span class="chip big info" data-bind="written"></span></div>' +
            '<div class="progress" role="progressbar" aria-label="Burn progress" aria-valuemin="0" aria-valuemax="100" data-bind="bar"><span data-bind="barFill"></span></div>' +
            '<p class="muted small" data-bind="burners"></p>' +
            '<div class="burn-bar" style="align-items:center;justify-content:space-between">' +
              '<label class="check"><input type="checkbox" data-setting="eject" data-bind="set_eject">Eject when done</label>' +
              '<label class="check" data-bind="previewRow"><input type="checkbox" data-setting="burn_preview" data-bind="set_burn_preview">Play each song</label>' +
              '<div data-region="cancel"></div></div>' +
          '</section>' +
          '<section class="card grow" aria-labelledby="writing-h">' +
            '<div class="section-head"><h2 id="writing-h" data-bind="tracksHead"></h2><span class="muted small" data-bind="count"></span></div>' +
            '<ol class="tracks" data-region="rows"></ol>' +
          '</section>' +
        '</div></div>';
    },
    binds: {
      chip: function (st) { var i = burnInfo(st); return { text: i.chip, attrs: { class: 'chip caps ' + i.tone } }; },
      headline: function (st) { return { text: burnInfo(st).headline }; },
      copyOf: function (st) {
        var r = st.run;
        return { hidden: !r || r.copies < 2, text: r ? capital(copyWord(r)) + ' of ' + r.copies : '' };
      },
      burners: function (st) {
        var list = (st.burn && st.burn.burners) || [];
        var word = { burn: null, finalise: 'finishing', verify: 'checking', done: 'done' };
        return { hidden: list.length < 2, text: capital(list.map(function (x) {
          return burnerName(x.drive) + ' ' + (x.failed ? 'stopped' : word[x.step] || x.percent + '%');
        }).join(' · ')) };
      },
      subline: function (st) { return { text: burnInfo(st).subline }; },
      previewRow: function (st) { return { hidden: !!st.image }; },  // a disc image has no songs to play
      tracksHead: function (st) { return { text: st.image ? 'Disc image' : 'Tracks' }; },
      grooves: function (st) {
        var b = burnInfo(st).b, writing = b.step === 'burn' || b.step === 'finalise' || b.step === 'verify';
        var tracks = burnTracks(st);
        var segs = B.disc.segmentsFor(tracks, writing ? { upTo: b.written } : { paleUnlessReady: true });
        return { style: { background: B.disc.grooves(segs, burnRoom(st)) } };
      },
      laser: function (st) {
        var b = burnInfo(st).b;
        return { hidden: b.step !== 'burn', style: { left: B.disc.laserLeft(b.written, burnRoom(st)).toFixed(2) + '%' } };
      },
      laserNote: function (st) {
        var step = burnInfo(st).b.step;
        return { text: step === 'burn' ? 'The pink dot is the laser, working its way out from the centre.' : step === 'finalise' ? 'Writing the table of contents.' : step === 'erase' ? 'Wiping from the centre out.' : step === 'verify' ? 'Reading a little of every track back.' : 'Faint rings aren’t ready yet.' };
      },
      pct: function (st) { return { text: burnInfo(st).b.percent + '%' }; },
      eta: function (st) {
        var b = burnInfo(st).b;
        if (b.step === 'finalise') { return { text: 'Almost done' }; }
        if (b.step === 'erase') { return { text: 'Wiping…' }; }
        if (b.step === 'verify') { return { text: 'Checking…' }; }
        if (b.step !== 'burn' || b.eta === null) { return { text: b.step === 'convert' ? 'Converting…' : 'Waiting for downloads' }; }
        return { text: 'About ' + B.fmtWords(b.eta) + ' left' };
      },
      written: function (st) {
        var b = burnInfo(st).b;
        if (st.image) { return { text: megabytes(b.total ? st.image.bytes * b.written / b.total : 0).replace(' MB', '') + ' of ' + megabytes(st.image.bytes) }; }
        return { text: fmt(b.written) + ' of ' + fmt(b.total || st.capacity.used) };
      },
      bar: function (st) { return { attrs: { 'aria-valuenow': String(burnInfo(st).b.percent) } }; },
      barFill: function (st) { return { style: { width: burnInfo(st).b.percent + '%' } }; },
      count: function (st) {
        var b = burnInfo(st).b, tracks = burnTracks(st);
        if (b.step !== 'burn' && b.step !== 'finalise' && b.step !== 'verify') {
          return { text: tracks.filter(function (t) { return t.status === 'ready'; }).length + ' of ' + tracks.length + ' ready' };
        }
        return { text: tracks.filter(function (t) { return t.end !== null && t.end <= b.written; }).length + ' of ' + tracks.length + ' written' };
      }
    },
    regions: {
      steps: function (st) {
        var b = burnInfo(st).b;
        var steps = st.image ? STEPS.filter(function (x) { return x[0] !== 'download' && x[0] !== 'convert'; }) : STEPS;  // an image is burned as it is
        steps = b.step === 'erase' || st.burn && st.burn.erased ? [['erase', 'Wipe']].concat(steps) : steps;
        if (b.check || b.step === 'verify') { steps = steps.concat([['verify', 'Check']]); }
        var at = steps.map(function (s) { return s[0]; }).indexOf(b.step);
        return steps.map(function (s, i) {
          var cls = i < at ? 'done' : (i === at ? 'current' : '');
          return '<li class="' + cls + '"' + (i === at ? ' aria-current="step"' : '') + '>' + (i < at ? I.check : '') + s[1] + '</li>';
        }).join('');
      },
      rows: function (st) {
        var b = burnInfo(st).b, writing = b.step === 'burn' || b.step === 'finalise' || b.step === 'verify';
        var tracks = burnTracks(st);
        return tracks.map(function (t, i) {
          var state, label, pct = 0;
          if (!writing) {
            var c = chipFor(t);
            state = t.status === 'ready' ? 'done' : 'wait';
            label = [c[0], c[1]];
          } else if (t.end !== null && b.written >= t.end) {
            state = 'done'; label = ['ok', 'Written'];
          } else if (t.start !== null && b.written > t.start) {
            state = 'current'; pct = Math.floor(100 * (b.written - t.start) / (t.end - t.start)); label = ['info', 'Writing ' + pct + '%'];
          } else {
            state = 'wait'; label = ['', 'Waiting'];
          }
          var bar = state === 'current' ? '<span class="mini-bar" aria-hidden="true"><span style="width:' + pct + '%"></span></span>' : '';
          return '<li class="track' + (state === 'current' ? ' current' : '') + '">' +
            '<span class="badge" aria-hidden="true" style="width:36px;height:36px;font-size:12px;background:' + B.color(t.color) + (state === 'done' ? '' : ';opacity:.45') + '">' +
              (state === 'current' ? I.note : (i + 1)) + '</span>' +
            '<span class="text"><span class="title">' + esc(t.title) + '</span>' + bar + '</span>' +
            '<span class="time">' + (t.size || fmt(t.duration)) + '</span>' + chip(label[0], esc(label[1])) + '</li>';
        }).join('');
      },
      cancel: function (st, ui) {
        var step = burnInfo(st).b.step;
        if (step === 'finalise') { return ''; }
        if (step === 'verify') { return '<button class="btn-ghost btn-small" data-action="cancelYes">Skip the check</button>'; }
        if (!ui.confirmCancel) { return '<button class="btn-ghost btn-small btn-danger" data-action="cancelAsk">Cancel burn</button>'; }
        var warning = step === 'burn' ? 'Stop now? This CD-R won’t be usable afterwards.' : 'Stop? The disc hasn’t been touched yet.';
        return '<div class="confirm" role="alertdialog" aria-label="Stop burning?"><p>' + warning + '</p><div class="btn-row">' +
          '<button class="btn-ghost btn-small" data-action="cancelNo">Keep burning</button>' +
          '<button class="btn-ghost btn-small btn-danger" data-action="cancelYes">Stop</button></div></div>';
      }
    }
  };

  /* ------------------------------------------------------------------ Burn complete */
  /* A row of the Done screen's side card. title and sub are this file's own words (sub may hold a link button). */
  function actionRow(tone, icon, title, sub, action, label) {
    return '<div class="action-row"><span class="tile ' + tone + '" aria-hidden="true">' + icon + '</span>' +
      '<span class="t2"><span class="row-title" style="font-size:15px">' + title + '</span><span class="muted small">' + sub + '</span></span>' +
      '<button class="btn-ghost btn-small" data-action="' + action + '" aria-label="' + label + ': ' + title + '">' + label + '</button></div>';
  }

  /* What the Done screen's cover is made of, in words. */
  function coverWords(d) {
    var art = (d.art || []).length;
    return d.cover ? 'your own cover.' : art >= 4 ? 'this cover, made from four of its songs’ pictures.'
      : art ? 'this cover, made from a song’s picture.' : 'this cover, made from ' + (d.count >= 4 ? 'the first four tracks.' : 'its tracks.');
  }

  function doneDisc(st) {
    return st.done || { name: '', tracks: [], colors: [], total: 0, took: 0, count: 0, speed: '16', mode: 'audio' };
  }

  S.done = {
    title: 'Burn complete', nav: 'burn',
    // Redrawn as the cover changes: your own picked or taken off, or the songs' pictures arriving
    regions: {
      doneCover: function (st) { var d = doneDisc(st); return B.disc.collage(d.colors, d.id, B.disc.pictures(d)); },
      doneStats: function (st) {
        var d = doneDisc(st), iso = d.mode === 'iso';
        var copies = (d.wanted || 1) < 2 ? '' : (d.copies === d.wanted ? d.copies + ' copies' : d.copies + ' of ' + d.wanted + ' copies' + (d.skipped ? ' (' + d.skipped + ' skipped)' : '')) + ' of ';
        return esc(iso ? capital(copies + 'the disc image, burned at ' + speedLabel(d.speed) + ' in ' + B.fmtWords(d.took) + '.')
          : copies + B.plural(d.count, 'track') + ', ' + fmt(d.total) + ', burned at ' + speedLabel(d.speed) + ' in ' + B.fmtWords(d.took) +
            '. It’s saved in your library with ' + coverWords(d));
      },
      extras: function (st) {
        var d = doneDisc(st);
        return actionRow('plain', I.folder, d.cover ? 'Your own cover' : 'Use your own cover',
            d.cover ? 'Or <button class="link-btn" data-action="removeCover">use the songs’ pictures</button>' : 'A picture of yours instead',
            'chooseCover', d.cover ? 'Change' : 'Choose') +
          actionRow('pink', I.image, 'Save the cover', 'To print or share', 'saveCover', 'Save') +
          actionRow('info', I.printer, 'Print a case insert', 'To cut out for a jewel case', 'printInsert', 'Print') +
          actionRow('ok', I.copy, 'Copy the tracklist', 'For a message or a post', 'copyTracklist', 'Copy');
      }
    },
    shell: function (st) {
      var d = doneDisc(st);
      var iso = d.mode === 'iso';  // a disc image, burned as it is: not music, and not in the library
      var rows = d.tracks.map(function (t, i) {
        return '<tr><td><span class="badge" style="background:' + B.color(t.color) + '">' + (i + 1) + '</span></td>' +
          '<th scope="row"><div class="col"><strong>' + esc(t.title) + '</strong><span class="muted small">' + esc(iso ? 'Burned as it is' : t.artist) + '</span></div></th>' +
          '<td class="num">' + esc(iso && st.image ? megabytes(st.image.bytes) : fmt(t.duration)) + '</td></tr>';
      }).join('');
      var badges = 'Burnt' + (d.checked ? ' · verified' : '') + (st.settings.eject ? ' · ejected' : '');
      return '<div class="page">' +
        '<section class="card hero" style="gap:48px">' +
          '<div class="hero-art">' + stars() +
            '<div class="pop" style="width:300px;height:300px"><div class="spinner" style="width:100%;height:100%" data-spin="done"' + (iso ? '' : ' data-grab') + '><div class="fill" data-region="doneCover"></div></div></div></div>' +
          '<div class="hero-text" style="gap:16px">' +
            '<p class="chip caps ok">' + I.check + badges + '</p>' +
            '<h1 class="h1-xl" style="font-size:48px">' + esc(d.name) + ' is ready</h1>' +
            '<p class="lede" data-region="doneStats"></p>' +
            '<div class="btn-row"><button class="btn" data-action="burnMore" data-count="1">' + I.disc + 'Burn another copy</button>' +
              '<button class="btn-ghost" data-action="' + (iso ? 'leaveImage' : 'finish') + '">Back to library</button></div>' +
            '<p class="row-sub">Or burn <button class="link-btn" data-action="burnMore" data-count="2">2 more</button>, ' +
              '<button class="link-btn" data-action="burnMore" data-count="3">3 more</button> or ' +
              '<button class="link-btn" data-action="burnMore" data-count="5">5 more</button>, one after another.</p>' +
            (iso ? '' : '<p class="muted small">Grab the cover and spin it to hear what’s on the disc.</p>') +
            (d.unchecked ? '<p class="row-sub">' + esc('It wasn’t checked after burning: ' + d.unchecked) + '</p>' : '') +
          '</div>' +
        '</section>' +
        '<div class="row">' +
          '<section class="card grow" aria-labelledby="ondisc-h"><h2 id="ondisc-h">On this disc</h2>' +
            '<table class="t"><thead><tr><th scope="col" style="width:9%">#</th><th scope="col" style="width:75%">' + (iso ? 'Disc image' : 'Track') + '</th><th scope="col" class="num" style="width:16%">' + (iso ? 'Size' : 'Length') + '</th></tr></thead>' +
            '<tbody>' + rows + '</tbody>' +
            (iso ? '' : '<tfoot><tr><td><br></td><th scope="row">Total' + (d.mode === 'audio' ? ', with 2-second gaps' : '') + '</th><td class="num">' + fmt(d.total) + '</td></tr></tfoot>') + '</table>' +
          '</section>' +
          (iso ? '' : '<section class="card side" aria-labelledby="extras-h"><h2 id="extras-h">Make it official</h2><div data-region="extras"></div></section>') +
        '</div></div>';
    }
  };

  /* ------------------------------------------------------------------ First-run setup */
  var TOOL_ICON = { 'yt-dlp': I.download, deno: I.code, ffmpeg: I.wave, burner: I.disc, reader: I.folder };

  function checkRow(tool) {
    var right, busy = tool.status === 'downloading' || tool.status === 'updating';
    if (tool.status === 'ready') {
      right = chip('ok', I.check + 'Ready');
    } else if (busy) {
      var p = Math.round((tool.progress || 0) * 100);
      right = chip('info', (tool.status === 'updating' ? 'Updating ' : 'Downloading ') + p + '%') +
        '<span class="mini-bar" style="width:100%"><span style="width:' + p + '%"></span></span>';
    } else if (tool.status === 'missing') {
      right = chip(tool.optional ? 'warn' : 'bad', tool.optional ? 'Optional' : 'Not found');
    } else if (tool.status === 'error') {
      right = chip('bad', 'Didn’t download');
    } else {
      right = chip('', 'Waiting');
    }
    var sub = esc(tool.purpose) + (tool.version && tool.status === 'ready' ? ' · ' + esc(tool.version) : '');
    var note = tool.note ? '<span class="row-sub note">' + esc(tool.note) + '</span>' : '';
    return '<li class="' + (busy ? 'busy' : '') + '"><span class="tile plain" aria-hidden="true">' + (TOOL_ICON[tool.id] || I.download) + '</span>' +
      '<span class="t2"><span class="row-title">' + esc(tool.name) + '</span><span class="row-sub">' + sub + '</span>' + note + '</span>' +
      '<span class="state">' + right + '</span></li>';
  }

  S.setup = {
    title: 'Welcome', nav: null,
    shell: function () {
      return '<div class="page narrow"><section class="card hero" style="flex-direction:column;align-items:stretch;gap:28px">' +
        '<div class="row" style="align-items:center;gap:32px">' +
          '<div class="hero-art" style="flex:none;padding:0" aria-hidden="true">' + stars() +
            '<div class="disc bright" data-spin="deco" style="width:168px;height:168px"><div class="hub" style="inset:30%"></div></div></div>' +
          '<div class="stack" style="flex:1 1 360px;gap:12px"><h1 style="font-size:44px">Welcome to BurnIT</h1>' +
            '<p class="lede">Before your first CD, BurnIT fetches two free tools it relies on. They go in your user folder, so nothing is installed system-wide and you won’t need an admin password.</p></div>' +
        '</div>' +
        '<ul class="checklist" data-region="checks"></ul>' +
        '<div class="burn-bar" style="align-items:center;justify-content:space-between">' +
          '<p class="muted small" style="flex:1 1 260px">Takes a minute or two. BurnIT checks for updates every time it starts, because YouTube changes often.</p>' +
          '<div class="stack" style="align-items:flex-end;gap:8px"><div class="btn-row" data-region="setupButtons"></div>' +
            '<span class="muted small" data-bind="setupNote"></span></div>' +
        '</div></section></div>';
    },
    binds: {
      setupNote: function (st) { return { text: st.setup_complete ? 'All set' : 'Setup keeps going in the background' }; }
    },
    regions: {
      checks: function (st) { return st.tools.map(checkRow).join(''); },
      setupButtons: function (st) {
        var failed = st.tools.some(function (t) { return t.status === 'error'; });
        return (failed ? '<button class="btn-ghost" data-action="updateEngine">' + I.refresh + 'Try again</button>' : '') +
          '<button class="btn" data-action="finishSetup">Continue to library' + I.right + '</button>';
      }
    }
  };

  /* ------------------------------------------------------------------ Settings */
  S.settings = {
    title: 'Settings', nav: 'settings',
    shell: function (st) {
      var seg = function (key, value, label) {
        return '<button data-action="setting" data-key="' + key + '" data-value="' + value + '"' + (typeof value === 'number' ? ' data-type="int"' : '') +
          ' data-bind="pick_' + key + '__' + value + '">' + label + '</button>';
      };
      var demo = !st.demo ? '' :
        '<section class="card demo-card" aria-labelledby="set-demo"><h2 id="set-demo">Demo engine</h2>' +
          '<p class="muted small">Nothing is really downloaded or burned: songs are little made-up tunes. Links containing <strong>private</strong>, <strong>region</strong> or <strong>flaky</strong> act up on purpose, and a <strong>/playlist?list=</strong> link acts like a playlist.</p>' +
          '<div class="switch-list">' +
            switchRow('demo_no_disc', 'Pretend there’s no disc', 'The next burn asks for a blank CD-R first') +
            switchRow('demo_fail_burn', 'Make burns fail', 'Burns stop at 43%, to show the failure screen') +
            switchRow('demo_fail_check', 'Make checks fail', 'With “Check the disc” on, track 2 won’t read back') +
            switchRow('demo_mini_disc', 'Blank discs are 8 cm minis', 'They hold 21 minutes, to show music that won’t fit the disc that goes in') +
            switchRow('demo_two_drives', 'Pretend there are two burners', 'So copies can be burned on both at once') +
          '</div></section>';
      return '<div class="page">' +
        '<div class="title-block"><button class="link-back" data-action="go" data-to="library">' + I.left + 'Library</button><h1>Settings</h1></div>' +
        '<div class="settings-grid">' +
          '<section class="card" aria-labelledby="set-discs"><h2 id="set-discs">Discs</h2>' +
            '<div class="field"><span class="label" id="lbl-type">Default disc type</span><div class="seg sunk" role="group" aria-labelledby="lbl-type" style="align-self:flex-start">' +
              seg('default_mode', 'audio', 'Audio CD') + seg('default_mode', 'mp3', 'MP3 CD') + '</div></div>' +
            '<div class="field"><span class="label" id="lbl-len">Blank discs</span><div class="seg sunk" role="group" aria-labelledby="lbl-len" style="align-self:flex-start">' +
              seg('disc_minutes', 80, '80 min') + seg('disc_minutes', 74, '74 min') + '</div>' +
              '<span class="muted small">Until a blank disc is in the drive. Then BurnIT reads how much that disc really holds.</span></div>' +
            '<div class="field"><label class="label" for="speed">Burn speed</label>' +
              '<select id="speed" class="select" data-setting="burn_speed" data-bind="val_burn_speed">' +
                '<option value="max">Fastest the drive allows</option><option value="24">24×</option><option value="16">16×</option><option value="8">8×</option>' +
              '</select><span class="muted small">Slower burns tend to play better in older car stereos. Each burner then remembers the speed that works for it, and you can change that on the Burn screen.</span></div>' +
            '<div class="switch-list">' +
              switchRow('level_volume', 'Even out volume', 'Brings quiet and loud uploads closer together') +
              switchRow('verify', 'Check the disc after burning', 'Reads it back to catch a bad burn') +
              '<label class="switch-row"><span class="t"><span class="row-title">Write song names onto the disc</span><span class="row-sub" data-bind="cdTextSub"></span></span>' +
                '<input class="sw" type="checkbox" role="switch" data-setting="cd_text" data-bind="set_cd_text"></label>' +
              switchRow('eject', 'Eject when done', 'Pops the tray so you know it’s finished') +
              switchRow('auto_start', 'Start as soon as a disc goes in', 'When BurnIT is waiting for a blank disc') +
            '</div></section>' +
          '<section class="card" aria-labelledby="set-engine"><h2 id="set-engine">Download engine and burning</h2>' +
            '<div data-region="toolRows"></div>' +
            '<div data-region="toolStatus"></div>' +
            '<div class="switch-list">' + switchRow('auto_update', 'Update automatically', 'Checks every time BurnIT starts') + '</div>' +
            '<div class="btn-row"><button class="btn-ghost btn-small" data-action="updateEngine">Check for updates now</button></div>' +
          '</section>' +
          '<section class="card" aria-labelledby="set-lib"><h2 id="set-lib">Library</h2>' +
            '<div class="field"><span class="label">Library folder</span><div class="form-row">' +
              '<span class="path">' + esc(st.data_folder || 'Not set') + '</span>' +
              '<button class="btn-ghost btn-small" data-action="openFolder">Open folder</button></div></div>' +
            '<div class="switch-list">' + switchRow('keep_audio', 'Keep downloaded audio', 'Burning again is instant, but it uses disk space') + '</div>' +
            '<div class="btn-row"><button class="btn-ghost btn-small btn-danger" data-action="clearCache">Clear downloaded audio</button></div>' +
          '</section>' +
          '<section class="card" aria-labelledby="set-look"><h2 id="set-look">Look and sound</h2>' +
            '<div class="switch-list">' +
              switchRow('sounds', 'Sound effects', 'Clicks, the tray, the laser and a chime at the end') +
              switchRow('burn_preview', 'Play each song while it burns', 'A few seconds of the track the laser is on') +
              switchRow('disc_music', 'Music while a disc spins', 'A disc plays its own songs as it turns by itself') +
              switchRow('spin_sound', 'Disc spin sound', 'A scratchy sound when you spin a disc where there’s no music') +
              switchRow('animations', 'Spinning discs', 'Also stops if your system is set to reduce motion') +
            '</div>' +
            '<div class="field"><span class="label" id="lbl-accent">Accent colour</span><div class="swatches" role="group" aria-labelledby="lbl-accent">' +
              ['#2D4BFF|Electric blue', '#7A3CFF|Violet', '#D6246E|Raspberry'].map(function (pair) {
                var p = pair.split('|');
                return '<button class="swatch" style="background:' + p[0] + '" aria-label="' + p[1] + '" data-action="setting" data-key="accent" data-value="' + p[0] + '" data-bind="pick_accent__' + p[0] + '"></button>';
              }).join('') +
            '</div></div>' +
          '</section>' +
          demo +
        '</div></div>';
    },
    binds: {
      // CD-Text: where this computer's burner can't write it, the switch says why and can't be turned on.
      set_cd_text: function (st) {
        var able = !st.cd_text || st.cd_text.able;
        return { checked: able && !!st.settings.cd_text, disabled: !able };
      },
      cdTextSub: function (st) {
        var able = !st.cd_text || st.cd_text.able;
        return { text: able ? 'CD-Text, for car stereos and players that show what’s playing' : 'Not on this computer. ' + st.cd_text.why };
      }
    },
    regions: {
      toolRows: function (st) {
        return st.tools.map(function (t) {
          var status = t.status === 'ready' ? chip('ok', I.check + (t.version ? esc(t.version) : 'Ready'))
            : t.status === 'missing' ? chip(t.optional ? 'warn' : 'bad', t.optional ? 'Optional' : 'Missing')
            : t.status === 'error' ? chip('bad', 'Didn’t download')
            : (t.status === 'downloading' || t.status === 'updating') ? chip('info', Math.round((t.progress || 0) * 100) + '%')
            : chip('', 'Waiting');
          return '<div class="tool-row"><span class="tile plain" aria-hidden="true">' + (TOOL_ICON[t.id] || I.download) + '</span>' +
            '<span class="t2"><span class="row-title">' + esc(t.name) + '</span><span class="row-sub">' + esc(t.purpose) + '</span>' +
            (t.note ? '<span class="row-sub note">' + esc(t.note) + '</span>' : '') + '</span>' + status + '</div>';
        }).join('');
      },
      toolStatus: function (st) {
        var busy = st.tools.filter(function (t) { return t.status === 'downloading' || t.status === 'updating'; })[0];
        if (busy) { return '<p class="chip info">' + esc((busy.status === 'updating' ? 'Updating ' : 'Downloading ') + busy.name + ' ' + Math.round(busy.progress * 100) + '%') + '</p>'; }
        var needed = st.tools.filter(function (t) { return !t.optional && t.id !== 'burner'; });
        var ready = needed.length && needed.every(function (t) { return t.status === 'ready'; });
        return ready ? '<p class="chip ok">' + I.check + 'Ready to download</p>' : '<p class="chip warn">Not set up yet</p>';
      }
    }
  };

  /* ------------------------------------------------------------------ No disc */
  /* A run of copies waiting for its next blank disc, or null. */
  function nextCopy(st) { return st.run && st.run.waiting && st.run.copies > 1 ? st.run : null; }

  /* After a copy fails: try it again, skip it, or stop (only while a run of copies is asking). */
  function copyChoices(st, retry) {
    var r = st.run;
    return '<div class="btn-row"><button class="btn" data-action="' + retry[0] + '">' + I.disc + esc(retry[1]) + '</button>' +
      '<button class="btn-ghost" data-action="skipCopy">' + (r.round > 1 ? 'Skip them' : 'Skip it') +
        (r.copy + (r.round || 1) <= r.copies ? ', go on to copy ' + (r.copy + (r.round || 1)) : '') + '</button>' +
      '<button class="btn-ghost" data-action="stopCopies">Stop here</button></div>' +
      '<p class="row-sub">' + (r.burned ? B.plural(r.burned, 'copy', 'copies') + ' of ' + r.copies + ' done so far. ' : '') +
      'Trying again or going on needs a new blank disc.</p>';
  }

  S.nodisc = {
    title: 'Insert a disc', nav: 'burn',
    shell: function (st) {
      var list = function (tone, icon, title, sub) {
        return '<li class="action-row" style="padding:4px 0;border:0"><span class="tile ' + tone + '" aria-hidden="true" style="width:36px;height:36px;border-radius:11px">' + icon + '</span>' +
          '<span class="t2"><span class="row-title" style="font-size:15px">' + title + '</span><span class="row-sub">' + sub + '</span></span></li>';
      };
      return '<div class="page">' +
        backLink(st) +
        '<section class="card hero" style="gap:48px">' +
          '<div class="hero-art" style="flex:1 1 380px" aria-hidden="true"><div class="drive-art">' +
            '<div class="tray"><div class="well"></div><div class="ghost"></div><div class="spindle"></div></div>' +
            '<div class="drive-face"><span class="led"></span><span class="eject"></span></div>' +
            '<div class="floating"><div class="disc bright" data-spin="deco" style="width:100%;height:100%"><div class="hub"></div></div></div>' +
            B.icon.star(26, '#FF4FA3', 'right:18px;top:120px') + B.icon.star(16, '#2D4BFF', 'left:6px;top:230px') +
          '</div></div>' +
          '<div class="hero-text" style="gap:16px">' +
            '<p class="chip caps info" role="status" data-bind="status"></p>' +
            '<h1 style="font-size:44px" data-bind="headline"></h1>' +
            '<p class="lede" data-bind="lede"></p>' +
            '<ul class="checklist" style="gap:2px;align-self:stretch">' +
              (st.image ? list('ok', I.check, 'CD-R', 'Any blank one the disc image fits on')
                : list('ok', I.check, 'CD-R, 80 minutes', 'The best choice for car and home stereos')) +
              list('info', I.refresh, 'CD-RW', 'Works too. BurnIT can wipe one that’s been used') +
              (st.image ? list('bad', I.x, 'DVDs, or CDs with something on', 'BurnIT burns disc images onto blank CDs only')
                : list('bad', I.x, 'DVDs, or CDs that already have music on', 'These can’t become a new audio CD')) +
            '</ul>' +
            '<div class="switch-list" style="align-self:stretch;border-top:1px solid var(--line-soft);border-bottom:1px solid var(--line-soft)">' +
              switchRow('auto_start', 'Start as soon as a disc goes in', 'BurnIT checks the drive every few seconds') + '</div>' +
            '<div class="btn-row" data-region="discButtons"></div>' +
          '</div>' +
        '</section></div>';
    },
    binds: {
      status: function (st) {
        var d = drive(st), r = nextCopy(st), every = everyBurner(st);
        if (r && (every || (d && d.media !== 'blank'))) {
          return { text: capital(copyWord(r, every ? st.drives.length : 1)) + ' of ' + r.copies + ' next' };
        }
        if (every) { return { text: 'Waiting for discs' }; }
        var text = !d ? 'No burner found' : d.media === 'used' ? 'That disc isn’t blank' : d.media === 'wrong' ? 'That’s not a CD' : 'Waiting for a disc';
        return { text: text };
      },
      headline: function (st) {
        var r = nextCopy(st), several = everyBurner(st) && (r ? r.copies - r.copy : st.copies - 1) > 0;
        return { text: several ? 'Pop in blank CD-Rs' : r && (r.burned || r.copy > 1) ? 'Pop in the next blank CD-R' : 'Pop in a blank CD-R' };
      },
      lede: function (st) {
        var d = drive(st), n = st.disc.tracks.filter(function (t) { return t.status !== 'error'; }).length, r = nextCopy(st);
        if (everyBurner(st) && (r || st.copies > 1)) {
          var soon = st.settings.auto_start ? ' Burning starts as soon as there’s one in.' : '';
          if (r) {
            return { text: (r.burned ? B.plural(r.burned, 'copy', 'copies') + ' done. Take ' + (r.burned === 1 ? 'it' : 'them') + ' out and put' : 'Put') +
              ' a blank disc in each burner for ' + copyWord(r, st.drives.length) + ' of ' + r.copies + '.' + soon };
          }
          return { text: linedUp(st, n) + ' lined up for ' + st.copies + ' copies, burned ' + st.drives.length +
            ' at a time. Put a blank CD-R in each burner.' + soon };
        }
        if (r) {
          return { text: (r.burned ? B.plural(r.burned, 'copy', 'copies') + ' done. Take ' + (r.burned === 1 ? 'it' : 'the last one') + ' out and put' : 'Put') + ' in a blank disc for copy ' + r.copy + ' of ' + r.copies + '.' +
            (st.settings.auto_start ? ' Burning starts as soon as it’s in.' : '') };
        }
        if (st.copies > 1 && !(d && d.media === 'used')) {
          return { text: linedUp(st, n) + ' lined up for ' + st.copies + ' copies. Burning starts as soon as there’s a blank disc in drive ' + (d ? d.id : '') + ', and asks for the next one after each.' };
        }
        if (d && d.media === 'used') {
          return { text: 'The disc in drive ' + d.id + ' already has something on it. Swap in a blank CD-R' + (d.rewritable ? ', or wipe this CD-RW,' : '') + ' to carry on.' };
        }
        if (d && d.media === 'wrong') { return { text: (st.image ? 'BurnIT burns disc images onto CDs only.' : 'DVDs and Blu-rays can’t be audio CDs.') + ' Swap in a blank CD-R to carry on.' }; }
        return { text: linedUp(st, n) + ' lined up. Burning starts as soon as there’s a blank disc in drive ' + (d ? d.id : '') + '.' };
      }
    },
    regions: {
      discButtons: function (st) {
        var d = drive(st);
        var wipe = d && d.media === 'used' && d.rewritable
          ? '<button class="btn-ghost btn-danger" data-action="eraseBurn">' + I.refresh + 'Wipe this CD-RW and burn</button>' : '';
        var r = nextCopy(st);
        return '<button class="btn" data-action="continueBurn">' + I.eject + 'Disc’s in, close the tray</button>' + wipe +
          (r ? '<button class="btn-ghost" data-action="stopCopies">' + (r.burned ? 'Stop at ' + B.plural(r.burned, 'copy', 'copies') : 'Stop the copies') + '</button>'
             : saveButtons(st));
      }
    }
  };

  /* ------------------------------------------------------------------ Download problems */
  function problemRow(t) {
    var fixed = t.status !== 'error';
    var why = fixed ? (t.status === 'ready' ? 'Sorted: downloaded and ready.' : 'Working on it…') : t.error;
    var id = esc(t.id), name = esc(t.title || t.url), actions = '';
    if (!fixed) {
      if (['network', 'engine', 'disc', 'file', 'missing'].indexOf(t.error_kind) >= 0) { actions += '<button class="btn btn-small" data-action="retry" data-id="' + id + '">Retry</button>'; }
      if (t.error_kind === 'engine') { actions += '<button class="btn-ghost btn-small" data-action="updateEngine">Update engine</button>'; }
      if (t.source !== 'disc' && (t.error_kind === 'region' || t.error_kind === 'unavailable')) { actions += '<button class="btn btn-small" data-action="findAnother" data-id="' + id + '">Find another copy</button>'; }
      actions += '<button class="btn-ghost btn-small" data-action="remove" data-id="' + id + '" aria-label="Remove ' + name + '">Remove</button>';
    } else {
      actions = t.status === 'ready' ? chip('ok', I.check + 'Sorted') : chip('info', esc(chipFor(t)[1]));
    }
    return '<li class="problem' + (fixed ? ' fixed' : '') + '">' +
      '<span class="tile ' + (fixed ? 'ok' : 'bad') + '" aria-hidden="true" style="width:40px;height:40px;border-radius:12px">' + (fixed ? I.check : '<strong>!</strong>') + '</span>' +
      '<span class="t2"><span class="row-title" style="overflow-wrap:anywhere">' + name + '</span>' +
        (t.artist ? '<span class="muted small">' + esc(t.artist) + '</span>' : '') +
        '<span class="why">' + esc(why) + '</span></span>' +
      '<span class="btn-row" style="flex:none;gap:8px">' + actions + '</span></li>';
  }

  S.problems = {
    title: 'Download problems', nav: 'burn',
    shell: function () {
      return '<div class="page">' +
        '<div class="title-block"><button class="link-back" data-action="backToTracks">' + I.left + 'Tracks</button>' +
          '<h1 data-bind="headline"></h1><p class="lede" role="status" data-bind="subline"></p></div>' +
        '<div data-region="banner"></div>' +
        '<div class="row">' +
          '<section class="card grow" aria-labelledby="fix-h"><h2 id="fix-h">Needs a look</h2><ul class="checklist" data-region="rows"></ul></section>' +
          '<section class="card side" aria-labelledby="now-h"><h2 id="now-h">If you burn now</h2>' +
            '<div class="disc capacity" aria-hidden="true" style="max-width:240px"><div class="layer" data-bind="grooves"></div><div class="hub"></div></div>' +
            '<div class="col" style="align-items:center;text-align:center"><span class="big-num" style="font-size:32px" data-bind="readyTime"></span><span class="muted small" data-bind="readySummary"></span></div>' +
            '<button class="btn display" data-action="burnWithout" data-bind="burnBtn">' + I.disc + '<span data-bind="burnLabel"></span></button>' +
            '<button class="btn-ghost" data-action="backToTracks">Back to tracks</button>' +
            '<p class="muted small">Anything you skip stays in this disc’s list, so you can try it again later.</p>' +
          '</section></div></div>';
    },
    binds: {
      headline: function (st) {
        var open = st.disc.tracks.filter(function (t) { return t.status === 'error'; });
        if (!open.length) { return { text: 'All sorted' }; }
        var files = open.every(function (t) { return t.source === 'file'; });
        var disc = open.every(function (t) { return t.source === 'disc'; });
        return { text: B.plural(open.length, 'track') + (files ? ' couldn’t be read' : disc ? ' couldn’t be copied' : ' didn’t download') };
      },
      subline: function (st) {
        var open = st.disc.tracks.filter(function (t) { return t.status === 'error'; }).length;
        var others = st.disc.tracks.length - open;
        if (open === 0) { return { text: 'Every track is ready. Burn whenever you like.' }; }
        if (others === 0) { return { text: 'Fix these to have something to burn.' }; }
        return { text: (others === 1 ? 'The other one is' : 'The other ' + others + ' are') + ' fine. Fix these, or burn without them.' };
      },
      grooves: function (st) {
        var ok = st.disc.tracks.filter(function (t) { return t.status !== 'error'; });
        return { style: { background: B.disc.grooves(B.disc.segmentsFor(ok, { paleUnlessReady: true }), st.capacity.capacity) } };
      },
      readyTime: function (st) { return { text: capText(st).used }; },
      readySummary: function (st) { return { text: B.plural(st.capacity.count, 'track') + ' · ' + capText(st).left + ' on the disc' }; },
      burnBtn: function (st) { return { disabled: st.capacity.count === 0 && st.capacity.waiting === 0 }; },
      burnLabel: function (st) {
        var n = st.disc.tracks.filter(function (t) { return t.status !== 'error'; }).length;
        return { text: n ? 'Burn ' + B.plural(n, 'track') : 'Nothing to burn' };
      }
    },
    regions: {
      banner: function (st) {
        // Only for YouTube's own trouble: a file that's gone or a scratched CD isn't the engine's fault.
        var open = st.disc.tracks.filter(function (t) { return t.status === 'error'; });
        var engine = open.some(function (t) { return t.error_kind === 'engine'; });
        var online = open.filter(function (t) { return t.error_kind === 'engine' || t.error_kind === 'network' || t.error_kind === 'unavailable'; });
        if (online.length < 2 && !engine) { return ''; }
        return '<div class="banner"><span class="tile" aria-hidden="true" style="background:#fff;color:var(--warn)">' + I.refresh + '</span>' +
          '<span class="t2"><span class="row-title" style="font-size:15px;color:var(--warn)">Lots of tracks failing at once?</span>' +
          '<span class="small">YouTube may have changed something. Updating the download engine usually sorts it out.</span></span>' +
          '<button class="btn-ghost btn-small btn-dark" data-action="updateEngine">Update engine</button></div>';
      },
      rows: function (st, ui) {
        var rows = ui.problemIds.map(function (id) {
          return st.disc.tracks.filter(function (t) { return t.id === id; })[0];
        }).filter(Boolean);
        if (!rows.length) { return '<li class="problem fixed"><span class="why">Nothing left to fix.</span></li>'; }
        return rows.map(problemRow).join('');
      }
    }
  };

  /* ------------------------------------------------------------------ Burn failed */
  function choosing(st) { return !!(st.run && st.run.choosing); }

  /* It burned all the way, but reading it back went wrong. */
  function checkFailed(st, f, grooves) {
    return '<div class="page">' +
      backLink(st) +
      '<section class="card hero" style="gap:48px">' +
        '<div class="hero-art" style="flex:1 1 340px;padding:24px 0" aria-hidden="true"><div style="position:relative;width:300px;height:300px">' +
          '<div class="disc" style="position:absolute;inset:0"><div class="layer" style="background:' + grooves + '"></div><div class="hub"></div></div>' +
          '<span class="sticker" style="left:-6%;bottom:2%">burned, but it won’t read back</span>' +
        '</div></div>' +
        '<div class="hero-text" style="gap:16px">' +
          '<p class="chip caps bad" role="alert">' + (choosing(st) ? capital(copyWord(st.run)) + ' of ' + st.run.copies + ' · ' : '') + 'The check failed</p>' +
          '<h1 style="font-size:44px">The disc burned, but doesn’t read back properly</h1>' +
          '<p class="lede">' + esc(f.message + (st.image ? ' It may not open properly. The disc image is fine, and ready to go again.'
            : ' It may skip or not play at all. Your music is fine, and ready to go again.')) + '</p>' +
          '<div class="note-box" style="align-self:stretch"><span class="row-title" style="font-size:15px">What probably happened</span>' +
            '<span class="row-sub">A cheap or scratched disc, or burning faster than this drive likes. Burning more slowly usually fixes it.</span></div>' +
          (choosing(st) ? copyChoices(st, ['retrySlow', 'Try ' + copyWord(st.run) + ' again at 8×']) :
          '<div class="btn-row"><button class="btn" data-action="retrySlow">' + I.disc + 'Try again at 8×</button>' +
            saveButtons(st) + '</div>') +
          '<p class="row-sub">Was it a CD-RW? Those can be wiped and used again.</p>' +
          '<details style="align-self:stretch;padding-top:12px;border-top:1px solid var(--line-soft)"><summary>Technical details</summary>' +
            '<p class="muted small" style="margin-top:8px">' + esc('Drive ' + (f.drive || '') + ', burned at ' + speedLabel(f.speed || '16') + ': ' + f.message) + '</p>' +
            '<div class="btn-row" style="margin-top:12px;align-items:center"><button class="btn-ghost btn-small" data-action="copyLog">Copy details</button>' +
            '<span class="muted small">Everything the drive said during this burn, to send to someone who’s helping. It includes your song names.</span></div></details>' +
        '</div>' +
      '</section></div>';
  }

  S.burnfailed = {
    title: 'Burn failed', nav: 'burn',
    shell: function (st, ui) {
      var f = st.failure || { percent: 0, track_number: 1, written: 0, total: 0, speed: '16', drive: 'D:', message: '' };
      var cap = burnRoom(st);
      var ready = burnTracks(st).filter(function (t) { return t.status === 'ready'; });
      var segs = B.disc.segmentsFor(ready, {}).filter(function (s) { return s.start < f.written; }).map(function (s) {
        return { start: s.start, end: Math.min(s.end, f.written), color: s.color };
      });
      var r = B.disc.radius(f.written, cap);
      var g = B.disc.grooves(segs, cap, ['#E5484D ' + r.toFixed(2) + '% ' + (r + 1.2).toFixed(2) + '%']);
      var n = st.disc.tracks.filter(function (t) { return t.status !== 'error'; }).length;
      var radio = function (value, title, sub, tag) {
        return '<label class="radio-card"><input type="radio" name="retry-speed" value="' + value + '" data-input="retrySpeed"' + (ui.retrySpeed === value ? ' checked' : '') + '>' +
          '<span class="t2" style="flex:1 1 auto;display:flex;flex-direction:column;gap:2px"><span class="row-title" style="font-size:15px">' + title + '</span><span class="row-sub">' + sub + '</span></span>' +
          (tag ? chip('ok', tag) : '') + '</label>';
      };
      var last = f.speed || '16', down = slower(last);
      var minutes = function (speed) {
        return 'About ' + B.plural(Math.max(1, Math.round((f.total || st.capacity.used) / ({ max: 24 }[speed] || Number(speed)) / 60)), 'minute') + ' for this disc';
      };
      var before = f.before_burn;
      if (f.after_burn) { return checkFailed(st, f, g); }
      return '<div class="page">' +
        backLink(st) +
        '<section class="card hero" style="gap:48px">' +
          '<div class="hero-art" style="flex:1 1 340px;padding:24px 0" aria-hidden="true"><div style="position:relative;width:300px;height:300px">' +
            '<div class="disc" style="position:absolute;inset:0"><div class="layer" style="background:' + g + '"></div><div class="hub"></div></div>' +
            (before ? '' : '<span class="stop-mark" style="left:' + B.disc.laserLeft(f.written, cap).toFixed(2) + '%">' + I.x + '</span>' +
            '<span class="coaster" style="left:58%;top:-8%;width:150px;height:150px"></span>' +
            '<span class="coaster" style="left:61%;top:-5%;width:132px;height:132px;border-width:2px;opacity:.7"></span>' +
            '<span class="sticker" style="left:-6%;bottom:2%">now a very shiny coaster</span>') +
          '</div></div>' +
          '<div class="hero-text" style="gap:16px">' +
            '<p class="chip caps bad" role="alert">' + (choosing(st) ? capital(copyWord(st.run)) + ' of ' + st.run.copies + ' · ' : '') + (before ? (st.image ? 'Couldn’t start the burn' : 'Couldn’t get the audio ready') : 'Burn stopped at ' + f.percent + '%') + '</p>' +
            '<h1 style="font-size:44px">' + (before ? 'The disc wasn’t touched' : 'That disc didn’t make it') + '</h1>' +
            '<p class="lede">' + esc(before
              ? 'Something went wrong ' + (st.image ? 'getting ready' : 'preparing the audio') + ', before the laser came on, so the CD-R is still blank. ' + f.message
              : st.image ? 'The drive stopped writing partway through, so this CD-R won’t open. The disc image is fine, and ready to go again.'
              : 'The drive stopped writing partway through track ' + f.track_number + ', so this CD-R won’t play. Your music is fine: all ' + B.plural(n, 'track') + ' are still downloaded and ready to go again.') + '</p>' +
            (before ? '' : '<div class="note-box" style="align-self:stretch"><span class="row-title" style="font-size:15px">What probably happened</span>' +
              '<span class="row-sub">A cheap or scratched disc, or burning faster than this drive likes. A busy or sleeping computer can interrupt a burn too.</span></div>') +
            '<fieldset class="fieldset" style="align-self:stretch"><legend>Next time, burn at</legend>' +
              (down !== last ? radio(down, speedLabel(down) + ', slower but steadier', minutes(down), 'Recommended') : '') +
              radio(last, speedLabel(last) + ', same as last time', down !== last ? 'If you think the disc itself was the problem' : 'As slow as burning goes') +
            '</fieldset>' +
            (choosing(st) ? copyChoices(st, ['retryBurn', 'Try ' + copyWord(st.run) + ' again']) :
            '<div class="btn-row"><button class="btn" data-action="retryBurn">' + I.disc + (before ? 'Try again' : 'Try again with a new disc') + '</button>' +
              saveButtons(st) + '</div>') +
            '<p class="row-sub">Was it a CD-RW? Those can be wiped and used again.</p>' +
            '<details style="align-self:stretch;padding-top:12px;border-top:1px solid var(--line-soft)"><summary>Technical details</summary>' +
              '<p class="muted small" style="margin-top:8px">' + esc('Drive ' + (f.drive || '') + ': ' + (f.message || 'write error') + (before ? '' : ' It happened ' + (st.image ? '' : 'during track ' + f.track_number + ' ') + 'at ' + speedLabel(f.speed || '16') + '.')) + '</p>' +
              '<div class="btn-row" style="margin-top:12px;align-items:center"><button class="btn-ghost btn-small" data-action="copyLog">Copy details</button>' +
              '<span class="muted small">Everything the drive said during this burn, to send to someone who’s helping. It includes your song names.</span></div></details>' +
          '</div>' +
        '</section></div>';
    }
  };

  B.screens.helpers = { capacityFor: capacityFor, audible: audible, slower: slower };
})(window.BurnIT);
