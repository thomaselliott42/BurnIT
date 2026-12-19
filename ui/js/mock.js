/* A pretend backend for opening the screens in an ordinary browser.

   It answers the same commands as burnit/api.py and produces state in the same shape as
   Controller.snapshot(), with timers instead of real work. It's only for designing and
   testing the screens: the app itself always talks to Python. The same magic words work
   as in the Python demo engine: links containing "private", "region" or "flaky", and
   playlist links (/playlist?list=...). The drive starts with a music CD in it, so
   "Edit a disc" has something to read. */
(function (B) {
  'use strict';

  B.createMock = function () {
    var SAMPLES = [
      ['Neon Rain', 'Coastline Arcade', 222], ['Glass Summer', 'Mira Holt', 245], ['Midnight Laundromat', 'The Velvet Tapes', 318],
      ['Slow Orbit', 'Juniper Lane', 431], ['Backseat Static', 'Polaroid Club', 236], ['Golden Hour Again', 'Sunny Okafor', 267],
      ['Lighthouse Radio', 'Fern & Fable', 393], ['Cassette Heart', 'Low Tide Social', 288], ['Paper Moons', 'Ada & the Satellites', 362],
      ['Night Ferry', 'Harbour Lights', 295], ['Velvet Highway', 'Night Bus Choir', 344], ['Static Bloom', 'Kite Season', 342],
      ['Afterglow Arcade', 'Pixel Harbour', 381], ['Sunday Satellite', 'Willa Grey', 279], ['Tidal Postcard', 'Coastline Arcade', 250]
    ];
    var MAX_COPIES = 10;  // as controller.py
    var GAP = 2, MAX_TRACKS = 99, MP3_BYTES = 700 * 1024 * 1024, BYTES_PER_SECOND = 320000 / 8;
    var SPEED = { max: 24, '24': 24, '16': 16, '8': 8 };
    var CHOICES = { default_mode: ['audio', 'mp3'], disc_minutes: [74, 80], burn_speed: ['max', '24', '16', '8'], accent: ['#2D4BFF', '#7A3CFF', '#D6246E'] };
    var BUSY = ['resolving', 'queued', 'downloading', 'ripping'];

    var settings = {
      default_mode: 'audio', disc_minutes: 80, burn_speed: '16', level_volume: true, verify: true, cd_text: true, eject: true,
      auto_start: true, auto_update: true, keep_audio: true, sounds: true, burn_preview: true, spin_sound: true, disc_music: true, animations: true,
      accent: '#2D4BFF', setup_done: false, demo_no_disc: false, demo_fail_burn: false, demo_fail_check: false, demo_mini_disc: false,
      demo_two_drives: false
    };
    var listeners = [];
    var ids = 1, colorSeq = 0, noticeIds = 1;
    var audioKeys = {};  // what's "downloaded" in this session
    var artKeys = {};  // the songs with a picture: YouTube ones once downloaded, or opened from the library
    var s = {
      phase: 'setup', burn: null, done: null, failure: null, notice: null, setupComplete: false, toolsBusy: false,
      media: 'used', inserted: false, burning: [], spans: [], skipFailed: false, attempts: {}, reading: false, lastBurn: null,
      copies: 1, run: null,  // how many copies the next burn makes; the copies being burned
      image: null,  // a disc image (.iso) being burned as it is, not the disc (see burn_image)
      tools: [
        { id: 'yt-dlp', name: 'yt-dlp', purpose: 'Downloads the audio from YouTube links', status: 'waiting', progress: 0, version: '', note: '' },
        { id: 'deno', name: 'Deno', purpose: 'Solves YouTube’s JavaScript checks for yt-dlp', status: 'waiting', progress: 0, version: '', note: '' },
        { id: 'ffmpeg', name: 'ffmpeg', purpose: 'Turns downloads into CD-quality audio (built in)', status: 'waiting', progress: 0, version: '', note: '' },
        { id: 'burner', name: 'Disc burning', purpose: 'Writes the CD (pretend, in the preview)', status: 'waiting', progress: 0, version: '', note: '' },
        { id: 'reader', name: 'Reading discs', purpose: 'Copies music off a CD so you can edit it', status: 'waiting', progress: 0, version: '', note: '' }
      ]
    };
    s.disc = { id: discId(), name: 'Untitled mix', mode: settings.default_mode, tracks: [], origin: null };
    s.second = { media: 'none', inserted: false };  // the pretend second burner, E: (empty to start with)
    s.driveChoice = '';  // the burner picked on the Burn screen, or 'all'
    var library = seedLibrary();
    var stopBurn = null;

    function hash(text) { var h = 5381; for (var i = 0; i < text.length; i++) { h = ((h * 33) ^ text.charCodeAt(i)) >>> 0; } return h; }
    function pick(url) { return SAMPLES[hash(url) % SAMPLES.length]; }
    function ok(extra) { return Object.assign({ ok: true }, extra || {}); }
    function refuse(message) { return { ok: false, message: message }; }
    function find(id) { return s.disc.tracks.filter(function (t) { return t.id === id; })[0] || null; }
    function busy(t) { return BUSY.indexOf(t.status) >= 0; }
    function videoId(url) {
      try {
        var u = new URL(url);
        if (/youtu\.be$/i.test(u.hostname)) { return u.pathname.replace(/^\//, '').split('/')[0]; }
        return u.searchParams.get('v') || '';
      } catch (e) { return ''; }
    }
    function safeKey(v) { return String(v || '').replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 64); }
    function isPlaylist(url) {
      try { var u = new URL(url); return u.searchParams.has('list') && !u.searchParams.has('v') && !/youtu\.be$/i.test(u.hostname); }
      catch (e) { return false; }
    }
    /* The first four songs with a picture, as Python's Controller._art_of. */
    function artOf(tracks) {
      var found = [];
      tracks.forEach(function (t) { if (t.key && artKeys[t.key] && found.length < 4 && found.indexOf(t.key) < 0) { found.push(t.key); } });
      return found;
    }
    function giveArt(tracks) {
      tracks.forEach(function (t) { if (t.key && (t.source || 'youtube') === 'youtube') { artKeys[t.key] = true; } });
    }

    /* The preview has no server for pictures: a song's is a square of one colour on another, as the
       Python demo's (see DemoDownloader.artwork), and "your own" cover a sunset. */
    var drawn = {};
    B.previewPicture = function (kind, key, version) {
      var name = kind + ':' + key + ':' + (version || '');
      if (drawn[name]) { return drawn[name]; }
      var canvas = document.createElement('canvas'), g = canvas.getContext('2d'), h = hash(name);
      canvas.width = canvas.height = 240;
      if (kind === 'cover') {
        var sky = g.createLinearGradient(0, 0, 0, 240);
        sky.addColorStop(0, '#2B1E5C'); sky.addColorStop(0.6, '#E84A5F'); sky.addColorStop(1, '#FFC857');
        g.fillStyle = sky; g.fillRect(0, 0, 240, 240);
        g.fillStyle = '#FFF3D6'; g.beginPath(); g.arc(120, 150, 46, 0, 2 * Math.PI); g.fill();
        g.fillStyle = '#161827'; g.fillRect(0, 176, 240, 64);
      } else {
        var colors = ['#23265E', '#FF7A59', '#F6E7C8', '#7ED6C1', '#B74BFF', '#5C7A99', '#FFC857', '#2B1E5C', '#E84A5F', '#3BB273'];
        var back = h % colors.length, front = (back + 1 + (h >>> 8) % (colors.length - 1)) % colors.length, side = 80 + (h >>> 16) % 80;
        g.fillStyle = colors[back]; g.fillRect(0, 0, 240, 240);
        g.fillStyle = colors[front]; g.fillRect((240 - side) / 2, (240 - side) / 3, side, side);
      }
      drawn[name] = canvas.toDataURL('image/jpeg', 0.9);
      return drawn[name];
    };

    function makeTrack(url) {
      var v = videoId(url);
      return { id: 'm' + (ids++), url: url, title: url, artist: '', duration: 0, status: 'resolving', progress: 0,
               error_kind: '', error: '', color: (colorSeq++) % 8, key: v ? safeKey(v) : '', source: 'youtube', disc_track: 0, path: '' };
    }

    /* Music files, as Python's add_files: the preview only knows their names. */
    var MUSIC = /\.(mp3|m4a|m4b|aac|flac|wav|wave|aif|aiff|aifc|ogg|oga|opus|wma|ape|wv|mka|caf|alac|webm|mp4|m4v|mov|mkv)$/i;
    var knownFiles = {};  // the pretend files on this computer
    var megabytes = B.megabytes;
    function addFiles(names) {
      if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
      names = (names || []).map(String).filter(function (n) { return n && n.charAt(0) !== '.'; });
      var music = [], skipped = [], images = [];
      names.forEach(function (n) {
        if (/\.cue$/i.test(n)) { images.push(n); }  // a disc image: its tracks come in
        else if (MUSIC.test(n)) { music.push(n); }
        else if (n.indexOf('.') < 0) { music.push(n + '/01 - ' + n + ' One.mp3', n + '/02 - ' + n + ' Two.mp3'); }  // a folder
        else { skipped.push(n); }
      });
      // As if each sheet played from the file of its own name beside it (album.cue, album.wav): that one stays out.
      var inside = images.map(function (n) { return n.replace(/\.cue$/i, '').toLowerCase(); });
      music = music.filter(function (n) { return inside.indexOf(n.replace(/\.[^./]+$/, '').toLowerCase()) < 0; }).slice(0, 300);
      var added = [], already = 0, fresh = !s.disc.tracks.length;
      music.forEach(function (name) {
        var key = 'f-' + (hash(name) % 1000000);
        if (s.disc.tracks.some(function (t) { return t.key === key; })) { already += 1; return; }
        var t = makeTrack('');
        var base = name.split('/').pop();
        t.source = 'file'; t.key = key; t.path = '/Users/you/Music/' + name;
        t.title = (base.replace(/\.[^.]+$/, '').replace(/_/g, ' ').replace(/^(?:\d{1,3}\s*[-.)]\s*|0\d\s+)/, '')
          .split(/\s+/).filter(Boolean).join(' ') || base).slice(0, 120);
        knownFiles[t.path] = true;
        s.disc.tracks.push(t);
        added.push(t.id);
      });
      images.forEach(function (name) {  // as if each one held these three songs
        ['Opening', 'In Between', 'Closing Time'].forEach(function (title, n) {
          var key = 'f-' + (hash(name) % 1000000) + 't0' + (n + 1);
          if (s.disc.tracks.some(function (t) { return t.key === key; })) { already += 1; return; }
          var t = makeTrack('');
          t.source = 'file'; t.key = key; t.path = '/Users/you/Music/' + name; t.disc_track = n + 1;
          t.title = title; t.artist = 'The Pretend Band';
          knownFiles[t.path] = true;
          s.disc.tracks.push(t);
          added.push(t.id);
        });
      });
      if (fresh && images.length === 1 && added.length && s.disc.name === 'Untitled mix') {
        s.disc.name = images[0].split('/').pop().replace(/\.cue$/i, '').slice(0, 80);  // its TITLE, in Python
      }
      if (added.length) { emit(); readFiles(added); }
      var notes = [];
      if (skipped.length) { notes.push('Skipped ' + skipped.slice(0, 3).join(', ') + (skipped.length > 3 ? ' and ' + (skipped.length - 3) + ' more' : '') + ': only music files can go on a disc.'); }
      if (already) { notes.push(already === 1 && !added.length ? 'That file is already on this disc.' : already + ' of them ' + (already === 1 ? 'was' : 'were') + ' already on this disc.'); }
      if (!added.length) {
        return refuse(notes.join(' ') || 'There’s no music in there. BurnIT takes MP3, M4A, FLAC, WAV, AIFF, OGG and other music files.');
      }
      if (notes.length) { notify(notes.join(' ')); }
      return ok({ added: added.length, ids: added });
    }
    function readFiles(ids) {
      setTimeout(function () {  // reading the tags
        ids.forEach(function (id) {
          var t = find(id);
          if (!t || t.status !== 'resolving') { return; }
          if (!knownFiles[t.path]) { fail(id, 'missing', '“' + t.path.split('/').pop() + '” isn’t where it was on this computer any more. Put it back and retry, or remove this track.'); return; }
          t.duration = pick(t.path + (t.disc_track || ''))[2]; t.status = 'queued';
          queueDownload(id);
        });
        emit();
      }, 400);
    }
    function apply(t, info) {
      t.url = info.url; t.title = info.title; t.artist = info.artist; t.duration = info.duration;
      t.key = info.key || t.key;
      t.status = 'queued'; t.progress = 0; t.error_kind = ''; t.error = '';
    }
    function info(url, index) {
      var p = index === undefined ? pick(url) : SAMPLES[index];
      return { url: url, title: p[0], artist: p[1], duration: p[2], key: safeKey(videoId(url)) || 'demo' + (hash(url) % 100000) };
    }
    function isYouTube(url) {
      try {
        var u = new URL(url), host = u.hostname.toLowerCase();
        return (u.protocol === 'http:' || u.protocol === 'https:') && (host === 'youtu.be' || host === 'youtube.com' || /\.youtube\.com$/.test(host));
      } catch (e) { return false; }
    }

    function seedLibrary() {
      var shelf = [
        ['Summer drive mix', '2026-11-14T16:12:00', [1, 3, 0, 2, 6, 4, 9, 7, 10, 5, 8, 14]],
        ['Gym bangers vol. 2', '2026-11-02T07:40:00', [11, 14, 4, 8, 1, 12, 0, 6, 9, 3, 10, 2]],
        ['Rainy Sunday', '2026-10-18T11:05:00', [5, 2, 7, 0, 9, 3, 11, 13, 6]],
        ['Mum’s birthday', '2026-09-30T18:20:00', [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]]
      ];
      return shelf.map(function (row, n) {
        var tracks = row[2].map(function (i) {
          var key = 'demo' + ('0000' + i).slice(-5);
          return { url: 'https://www.youtube.com/watch?v=' + key, title: SAMPLES[i][0], artist: SAMPLES[i][1], duration: SAMPLES[i][2],
                   color: i % 8, key: key, source: 'youtube' };
        });
        var total = tracks.reduce(function (a, t) { return a + t.duration + GAP; }, 0);
        return { id: 'seed' + n, name: row[0], mode: 'audio', burned_at: row[1], total: total, tracks: tracks };
      });
    }

    function capacitySeconds(mode, holds) { return mode === 'mp3' ? mp3Bytes(holds) / BYTES_PER_SECOND : holds || settings.disc_minutes * 60; }
    function mp3Bytes(holds) { return holds ? holds * 75 * 2048 : MP3_BYTES; }  // as data: 2048 bytes a sector

    /* What the blank disc in the burner picked holds, as drives() says (burning on every burner, the
       smallest blank disc among them; null if none is in). */
    function discSeconds() {
      var held = burners().filter(function (d) { return d.media === 'blank' && d.capacity; }).map(function (d) { return d.capacity; });
      return held.length ? Math.min.apply(null, held) : null;
    }

    function summarize() {
      var mode = s.disc.mode, holds = discSeconds();
      var cap = capacitySeconds(mode, holds), gap = mode === 'audio' ? GAP : 0;
      var used = 0, count = 0, slots = {};
      s.disc.tracks.forEach(function (t) {
        if (t.status === 'error' || t.duration <= 0) { return; }
        var start = used;
        used += t.duration + gap;
        count += 1;
        slots[t.id] = { start: start, end: start + t.duration, fits: used <= cap + 1e-6 && (mode !== 'audio' || count <= MAX_TRACKS) };
      });
      var tooMany = mode === 'audio' && count > MAX_TRACKS;
      return {
        slots: slots,
        summary: {
          mode: mode, capacity: cap, from_disc: !!holds, used: used, left: cap - used, over: used > cap + 1e-6 || tooMany, too_many: tooMany,
          count: count, used_mb: used * BYTES_PER_SECOND / 1048576, capacity_mb: mp3Bytes(holds) / 1048576,
          ready: s.disc.tracks.filter(function (t) { return t.status === 'ready'; }).length,
          waiting: s.disc.tracks.filter(busy).length,
          saved: s.disc.tracks.filter(function (t) { return t.status === 'saved'; }).length,
          failed: s.disc.tracks.filter(function (t) { return t.status === 'error'; }).length
        }
      };
    }

    function drives() {
      var list = [{ id: 'D:', name: 'DVD-RW drive (pretend)', media: s.media, inserted: s.inserted }];
      if (settings.demo_two_drives) { list.push({ id: 'E:', name: 'CD-RW drive (pretend)', media: s.second.media, inserted: s.second.inserted }); }
      return list.map(function (d) {
        var media = settings.demo_no_disc && !d.inserted ? 'none' : d.media;
        var maker = media === 'blank' ? 'Pretend Media' : '';
        // A blank disc says how much it holds: an 80-minute CD-R a little under 80 minutes, or a mini 21.
        var holds = media === 'blank' ? (settings.demo_mini_disc ? 21 * 60 : 359847 / 75) : null;
        return { id: d.id, name: d.name, media: media, rewritable: false, maker: maker, capacity: holds, speed: advice(maker) };
      });
    }

    /* The burners a burn uses, as controller.py's _burners: the one picked, or every one. */
    function burners() {
      var all = drives();
      if (s.driveChoice === 'all') { return all; }
      return [all.filter(function (d) { return d.id === s.driveChoice; })[0] || all[0]];
    }
    function everyBurner() { return s.driveChoice === 'all' && drives().length > 1; }
    function setMedia(id, media) {
      var d = id === 'E:' ? s.second : s;
      d.media = media; d.inserted = media === 'blank';
    }

    /* The speed that suits the drive, as speeds.py keeps it (here, for this visit only). */
    var STEPS = ['max', '24', '16', '8'];
    var speeds = null;  // the drive's record, with one for each maker of disc: { speed, why, failed, bad, makers }
    function advice(maker) {
      if (!speeds) { return { speed: settings.burn_speed, why: 'settings', failed: '', maker: '' }; }
      var own = maker && speeds.makers[maker], use = own || speeds;
      return { speed: use.speed, why: use.why, failed: use.failed, maker: own ? maker : '' };
    }
    function remember(maker, change) {
      function blank() { return { speed: '16', why: 'worked', failed: '', bad: [] }; }
      speeds = speeds || Object.assign(blank(), { makers: {} });
      change(speeds);
      if (maker) { speeds.makers[maker] = speeds.makers[maker] || blank(); change(speeds.makers[maker]); }
    }
    function speedWorked(maker, speed) {
      remember(maker, function (r) { r.speed = speed; r.why = 'worked'; r.failed = ''; r.bad = r.bad.filter(function (x) { return x !== speed; }); });
    }
    function speedFailed(maker, speed) {
      remember(maker, function (r) {
        if (r.bad.indexOf(speed) < 0) { r.bad.push(speed); }
        var next = STEPS.slice(STEPS.indexOf(speed) + 1).filter(function (x) { return r.bad.indexOf(x) < 0; })[0] || '8';
        r.speed = next; r.why = 'failed'; r.failed = speed;
      });
    }
    function chooseSpeed(maker, speed) {  // with no maker (no blank disc in), for every disc
      if (advice(maker).speed === speed) { return; }
      function choose(r) { r.speed = speed; r.why = 'chosen'; r.failed = ''; }
      remember(maker, choose);
      if (!maker) { Object.keys(speeds.makers).forEach(function (m) { choose(speeds.makers[m]); }); }
    }

    function current() {
      var w = s.burn ? s.burn.written : 0;
      for (var i = 0; i < s.spans.length; i++) {
        if (w < s.spans[i].end) { return { current: i, current_id: s.spans[i].id, current_key: s.spans[i].key }; }
      }
      return { current: null, current_id: null, current_key: null };
    }

    function snapshot() {
      var lay = summarize();
      return JSON.parse(JSON.stringify({
        app: 'BurnIT', version: '0.2.0 (browser preview)', demo: true, platform: 'browser', phase: s.phase,
        disc: {
          id: s.disc.id, name: s.disc.name, mode: s.disc.mode, origin: s.disc.origin,
          tracks: s.disc.tracks.map(function (t) {
            var slot = lay.slots[t.id];
            return Object.assign({}, t, { fits: slot ? slot.fits : true, start: slot ? slot.start : null, end: slot ? slot.end : null,
              has_audio: !!audioKeys[t.key], can_open: isYouTube(t.url), art: !!artKeys[t.key] });
          }),
          cover: s.disc.cover || '', art: artOf(s.disc.tracks.filter(function (t) { return t.status !== 'error'; }))
        },
        capacity: lay.summary, burn: s.burn ? Object.assign({}, s.burn, current()) : null,
        done: s.done && Object.assign({}, s.done, { art: artOf(s.done.tracks) }), failure: s.failure, drives: drives(),
        image: s.image && s.phase !== 'idle' ? s.image : null,
        drive_choice: everyBurner() ? 'all' : burners()[0].id,
        copies: s.copies, run: s.run ? { copies: s.run.copies, copy: s.run.copy, round: s.run.round || 1, burned: s.run.burned,
                                         waiting: s.run.waiting, choosing: s.run.choosing } : null,
        library: library.map(function (e) {
          return { id: e.id, name: e.name, mode: e.mode, burned_at: e.burned_at, saved_at: e.saved_at || '', total: e.total, count: e.tracks.length,
                   colors: e.tracks.slice(0, 4).map(function (t) { return t.color; }), cover: e.cover || '', art: artOf(e.tracks),
                   tracks: e.tracks.map(function (t) { return { key: t.key, duration: t.duration, color: t.color, has_audio: !!audioKeys[t.key] }; }) };
        }),
        settings: settings, cd_text: { able: true, why: '' }, tools: s.tools, setup_complete: s.setupComplete, notice: s.notice, media: '', reading_disc: s.reading,
        data_folder: 'C:\\Users\\you\\AppData\\Roaming\\BurnIT\\demo'
      }));
    }

    function emit() { var snap = snapshot(); listeners.forEach(function (cb) { cb(snap); }); }
    function notify(text, tone) { s.notice = { id: noticeIds++, text: text, tone: tone || 'info' }; emit(); }

    /* ---------- background jobs ---------- */
    function fail(id, kind, message) {
      var t = find(id);
      if (!t) { return; }
      t.status = 'error'; t.progress = 0; t.error_kind = kind; t.error = message;
      emit();
    }

    function resolve(id, download) {
      setTimeout(function () {
        var t = find(id);
        if (!t) { return; }
        var low = t.url.toLowerCase();
        if (low.indexOf('private') >= 0) { fail(id, 'private', 'This video is private, so only its owner can play it.'); return; }
        if (low.indexOf('region') >= 0) {
          var p = info(t.url);
          t.title = p.title; t.artist = p.artist; t.duration = p.duration; t.key = t.key || p.key;
          fail(id, 'region', 'This upload isn’t available in your country.');
          return;
        }
        var infos = isPlaylist(t.url)
          ? [0, 1, 2].map(function (i) { return info('https://www.youtube.com/watch?v=demo' + (hash(t.url + i) % 100000)); })
          : [info(t.url)];
        apply(t, infos[0]);
        var known = {}, extra = [];
        s.disc.tracks.forEach(function (x) { known[x.url] = true; known[x.key] = true; });
        infos.slice(1).forEach(function (inf) {
          if (known[inf.url] || known[inf.key]) { return; }
          known[inf.url] = known[inf.key] = true;
          var n = makeTrack(inf.url);
          apply(n, inf);
          extra.push(n);
        });
        var at = s.disc.tracks.indexOf(t) + 1;
        Array.prototype.splice.apply(s.disc.tracks, [at, 0].concat(extra));
        emit();
        [t].concat(extra).forEach(function (x) { queueDownload(x.id); });
      }, 800);
    }

    var active = 0, waiting = [];
    function queueDownload(id) { waiting.push(id); pump(); }
    function pump() {
      while (active < 2 && waiting.length) {
        var t = find(waiting.shift());
        if (t && t.status === 'queued') { active += 1; download(t.id); }
      }
    }
    function download(id) {
      var t = find(id);
      if (audioKeys[t.key]) { t.status = 'ready'; t.progress = 1; giveArt([t]); active -= 1; emit(); pump(); return; }
      t.status = 'downloading'; t.progress = 0;
      var attempt = (s.attempts[t.url] || 0) + 1;
      s.attempts[t.url] = attempt;
      emit();
      var step = 0;
      var timer = setInterval(function () {
        var cur = find(id);
        function stop() { clearInterval(timer); active -= 1; pump(); }
        if (!cur || cur.status !== 'downloading') { stop(); return; }
        step += 1;
        if (cur.url.toLowerCase().indexOf('flaky') >= 0 && attempt === 1 && step === 10) {
          stop(); fail(id, 'network', 'The connection dropped halfway through the download.'); return;
        }
        cur.progress = step / 20;
        if (step >= 20) { cur.status = 'ready'; cur.progress = 1; audioKeys[cur.key] = true; giveArt([cur]); stop(); }
        emit();
      }, 90);
    }

    function ripAll() {
      var t = s.disc.tracks.filter(function (x) { return x.source === 'disc' && x.status === 'queued'; })[0];
      if (!t) { return; }
      t.status = 'ripping'; t.progress = 0;
      emit();
      var step = 0;
      var timer = setInterval(function () {
        var cur = find(t.id);
        if (!cur || cur.status !== 'ripping') { clearInterval(timer); ripAll(); return; }
        step += 1;
        cur.progress = step / 12;
        if (step >= 12) { clearInterval(timer); cur.status = 'ready'; cur.progress = 1; audioKeys[cur.key] = true; emit(); ripAll(); return; }
        emit();
      }, 90);
    }

    /* The discs in this round's burners have been burned (or spoilt). */
    function usedUp() { (s.roundDrives || ['D:']).forEach(function (id) { setMedia(id, 'used'); }); }
    function speedFactor() { return SPEED[s.burn ? s.burn.speed : settings.burn_speed] || 16; }

    function queueSaved() {
      s.disc.tracks.forEach(function (t) {
        if (t.status === 'saved') { t.status = 'queued'; t.progress = 0; queueDownload(t.id); }
      });
    }

    function checkDiscAndBegin(force) {
      var chosen = burners(), blank = chosen.filter(function (d) { return d.media === 'blank'; }), drive = blank[0];
      // Burning on every burner, each one the copies left need gets a blank disc first (or "Disc's in" says go).
      var left = s.run && s.run.waiting ? s.run.copies - s.run.copy + 1 : s.copies;
      if (drive && everyBurner() && !force && blank.length < Math.min(left, chosen.length)) { drive = null; }
      if (!drive) { s.phase = 'no_disc'; return 'no_disc'; }
      var resume = s.run && s.run.waiting;  // the next copy's blank disc
      var lay = summarize().summary;
      if (s.image && drive.capacity && s.image.seconds > drive.capacity) {
        if (!resume) { s.phase = 'idle'; }
        notify('“' + s.image.name + '” is ' + megabytes(s.image.bytes) + ', and the blank disc in the drive holds ' +
               megabytes(drive.capacity * 75 * 2048) + '. Put in a bigger disc.', 'error');
        return 'too_small';
      }
      if (!s.image && lay.over && lay.from_disc) {  // the music won't fit the disc that went in: say so, as overfilling does
        if (!resume) { s.phase = 'idle'; }
        notify(lay.mode === 'mp3'
          ? 'The blank disc in the drive holds ' + megabytes(mp3Bytes(drive.capacity)) + ', but these tracks need ' + megabytes(lay.used_mb * 1048576) + '. Remove a few, or put in a bigger disc.'
          : 'The blank disc in the drive holds ' + B.fmt(drive.capacity) + ', but these tracks need ' + B.fmt(lay.used) +
            '. Remove a few, put in a longer disc, or switch to MP3 CD.', 'error');
        return 'too_small';
      }
      s.phase = 'burning';
      s.burnMaker = drive.maker;
      s.burn = { step: resume ? 'burn' : 'download', drive: drive.id, speed: drive.speed.speed, written: 0, total: resume ? s.run.total : 0,
                 percent: 0, converted: 0, eta: null, started: null, check: !!settings.verify && !s.image };
      if (resume) {
        s.run.waiting = false; s.spans = s.run.spans.slice(); stopBurn = s.run.stop;
        s.run.next();
        return 'burning';
      }
      s.spans = [];
      // A run: one or more copies, as controller.py's _burn_copies makes them.
      s.run = { copies: s.copies, copy: 1, burned: 0, skipped: 0, waiting: false, choosing: false, results: [], started: null };
      runBurn();
      return 'burning';
    }

    /* Between copies: ask for the next blank disc (continue_burn carries on). */
    function askForDisc() {
      s.run.waiting = true; s.run.choosing = false;
      s.phase = 'no_disc'; s.burn = null; s.spans = []; s.failure = null;
    }

    /* The run is over: show what was burned. quiet: it was left part way, so just say so. */
    /* Every disc being made has an id: its library entry's once it's kept there. */
    function discId() { return 'disc' + Math.random().toString(16).slice(2, 12); }
    /* The id to keep the disc being made under: its own, unless that one's burned (then a new one). */
    function keepAs(id) {
      var kept = library.filter(function (e) { return e.id === id; })[0];
      return kept && kept.burned_at ? discId() : id;
    }
    /* As Python's Library.put: first on the shelf, in place of one kept under the same id. */
    function keep(id, tracks, total, burned) {
      var now = new Date().toISOString();
      var entry = { id: id, name: s.disc.name, mode: s.disc.mode, burned_at: burned ? now : '', saved_at: burned ? '' : now,
                    total: total, tracks: tracks, cover: s.disc.cover || '' };
      library = [entry].concat(library.filter(function (e) { return e.id !== id; }));
      return entry;
    }
    function libraryTrack(t) {
      return { url: t.url, title: t.title, artist: t.artist, duration: t.duration, color: t.color, key: t.key, source: t.source, path: t.path || '' };
    }

    /* The id of the disc to give a cover of your own, as controller.py's _cover_of, or ''. */
    function coverOf(which) {
      if (which === 'disc') { s.disc.id = keepAs(s.disc.id); return s.disc.id; }  // opened from a burned disc: one of its own now
      return which === 'done' && s.done && s.done.mode !== 'iso' ? s.done.id : '';
    }
    function showCover(id, cover) {
      if (s.disc.id === id) { s.disc.cover = cover; }
      if (s.done && s.done.id === id) { s.done.cover = cover; }
      library.forEach(function (e) { if (e.id === id) { e.cover = cover; } });
    }

    /* Why there's no cover or insert for that disc (as controller.py's _cover_disc), or ''. */
    function coverProblem(which, what) {
      if (which !== 'done' && which !== 'disc') { return 'BurnIT doesn’t know which disc that cover is for.'; }
      if (which === 'done') { return !s.done || s.done.mode === 'iso' ? 'There’s no finished disc to ' + what + ' for.' : ''; }
      if (s.disc.tracks.some(function (t) { return t.status === 'resolving'; })) { return 'Wait until every song’s name and length have been read.'; }
      return s.disc.tracks.some(function (t) { return t.status !== 'error'; }) ? '' : 'Add some tracks first, to ' + what + ' for them.';
    }

    function finishRun(ruined, quiet) {
      var r = s.run, results = r.results;
      s.run = null; s.copies = 1; stopBurn = null; s.burn = null; s.spans = []; s.failure = null;
      if (!results.length) { s.phase = 'idle'; s.image = null; notify('Stopped. No copies were burned.'); return; }
      var run = { took: (Date.now() - r.started) / 1000, speed: results[results.length - 1].speed,
                  unchecked: results.map(function (x) { return x.unchecked; }).filter(Boolean)[0] || '',
                  copies: results.length, wanted: r.copies, skipped: r.skipped };
      if (s.image) {  // a disc image isn't music: it doesn't go in the library
        var item = { title: s.image.name, artist: 'Disc image · ' + megabytes(s.image.bytes), duration: s.image.seconds, color: 0 };
        s.done = Object.assign({ id: 'image' + Date.now(), name: s.image.name, mode: 'iso', count: 1, total: s.image.seconds,
                                 tracks: [item], colors: [0], checked: false }, run);
      } else {
        var written = s.disc.tracks.filter(function (t) { return s.burning.indexOf(t.id) >= 0; });
        var tracks = written.map(libraryTrack);
        var entry = keep(keepAs(s.disc.id), tracks, r.total, true);
        s.disc.id = entry.id;
        s.lastBurn = tracks;
        s.done = Object.assign({ id: entry.id, name: s.disc.name, mode: s.disc.mode, count: tracks.length, total: r.total, tracks: tracks,
                                 cover: s.disc.cover || '',
                                 colors: tracks.slice(0, 4).map(function (t) { return t.color; }),
                                 checked: results.every(function (x) { return x.checked; }) }, run);
      }
      if (quiet) {
        s.done = null;
        notify('Stopped after ' + results.length + ' of ' + r.copies + ' copies.' + (s.image ? '' : ' It’s saved in your library.'));
        return;
      }
      s.phase = 'done';
      if (ruined) { notify('Stopped. The disc in the drive can’t be used now, so grab a fresh one next time.'); } else { emit(); }
    }

    function runBurn() {
      var timers = [];
      function later(fn, ms) { timers.push(setTimeout(fn, ms)); }
      function every(fn, ms) { var t = setInterval(fn, ms); timers.push(t); return t; }
      function clearAll() { timers.forEach(function (t) { clearTimeout(t); clearInterval(t); }); timers = []; }

      stopBurn = function () {
        if (s.burn && s.burn.step === 'verify') { clearAll(); finish('The check was stopped before it finished.'); return; }
        var ruined = s.burn && s.burn.step === 'burn';
        clearAll();
        if (ruined) { usedUp(); }
        if (s.run && s.run.results.length) { finishRun(ruined); return; }  // the copies not started are dropped
        s.run = null; s.copies = 1;
        s.phase = 'idle'; s.burn = null; s.spans = []; s.image = null;
        notify(ruined ? 'Burn stopped. That CD-R can’t be used now, so grab a fresh one.' : 'Burn cancelled. The disc wasn’t touched.');
      };
      s.run.stop = stopBurn;

      if (s.image) {  // a disc image: nothing to download or convert, it's burned as it is
        s.spans = [{ id: 'image', key: '', start: 0, end: s.image.seconds }]; s.burning = [];
        s.burn.total = s.image.seconds; s.run.total = s.burn.total; s.run.spans = s.spans.slice(); s.run.next = write;
        later(write, 200);
        return;
      }
      queueSaved();
      var wait = every(function () {
        var wanted = s.disc.tracks.filter(function (t) { return !(s.skipFailed && t.status === 'error'); });
        if (wanted.some(function (t) { return t.status === 'error'; })) {
          clearAll(); s.phase = 'download_problems'; s.burn = null; emit(); return;
        }
        if (wanted.some(function (t) { return busy(t) || t.status === 'saved'; })) { return; }
        clearInterval(wait);
        var ready = s.disc.tracks.filter(function (t) { return t.status === 'ready'; });
        var gap = s.disc.mode === 'audio' ? GAP : 0, at = 0;
        s.spans = ready.map(function (t) { var span = { id: t.id, key: t.key, start: at, end: at + t.duration + gap }; at = span.end; return span; });
        s.burning = ready.map(function (t) { return t.id; });
        s.burn.step = 'convert'; s.burn.total = at; emit();
        var n = 0;
        var conv = every(function () {
          n += 1; s.burn.converted = Math.min(ready.length, n); s.burn.percent = Math.round(100 * s.burn.converted / ready.length); emit();
          if (n >= ready.length) {  // converted once, for every copy
            clearInterval(conv);
            s.run.total = s.burn.total; s.run.spans = s.spans.slice(); s.run.next = write;
            later(write, 200);
          }
        }, 120);
      }, 250);

      function write() {
        var total = s.burn.total, r = s.run, left = r.copies - r.results.length - r.skipped;
        // Burning on every burner, a round takes each one with a blank disc in, up to the copies left.
        var inRound = everyBurner() ? burners().filter(function (d) { return d.media === 'blank'; }).map(function (d) { return d.id; }).slice(0, left) : [];
        s.roundDrives = inRound.length ? inRound : [s.burn.drive];
        r.round = s.roundDrives.length;
        r.copy = r.results.length + r.skipped + 1;
        Object.assign(s.burn, { step: 'burn', written: 0, percent: 0, started: Date.now(), eta: total / speedFactor(),
          burners: r.round > 1 ? s.roundDrives.map(function (id, i) { return { drive: id, step: 'burn', percent: 0, pace: 1 + 0.08 * i }; }) : [] });
        if (!s.run.started) { s.run.started = s.burn.started; }
        emit();
        var step = 0, steps = 220;
        var t = every(function () {
          step += 1;
          var fraction = step / steps, b = s.burn;
          if (settings.demo_fail_burn && fraction >= 0.43) { clearAll(); usedUp(); failBurn('The drive reported a write error and stopped.'); return; }
          b.written = total * fraction;
          b.percent = Math.floor(100 * fraction);
          b.burners.forEach(function (x) {  // the others run a little ahead of the first
            x.percent = Math.min(100, Math.floor(100 * fraction * x.pace));
            if (x.percent >= 100) { x.step = b.check ? 'verify' : 'done'; }
          });
          var elapsed = (Date.now() - b.started) / 1000;
          b.eta = b.written > total * 0.02 ? (total - b.written) * elapsed / b.written : (total - b.written) / speedFactor();
          if (step >= steps) {
            clearInterval(t); usedUp();
            b.step = 'finalise'; b.percent = 100;
            later(b.check ? check : function () { finish(s.image && settings.verify ? 'BurnIT can only check music CDs.' : ''); }, 600);
          }
          emit();
        }, 100);
      }

      /* Like the demo engine: read a little of every track back. */
      function check() {
        s.burn.step = 'verify';
        s.burn.burners.forEach(function (x) { x.step = 'verify'; });
        emit();
        later(function () {
          if (!settings.demo_fail_check) { finish(''); return; }
          var n = Math.min(2, s.spans.length);
          failBurn('Track ' + n + ' wouldn’t read back in the middle.', true);
        }, 1800);
      }

      /* One copy is done: on to the next blank disc, or the Done screen. */
      function finish(unchecked) {
        var b = s.burn, r = s.run;
        burnLog(['   | Fixating...', '   | (it ended with exit code 0)'].concat(
          b.check ? ['== Checking the disc', unchecked ? 'Not checked: ' + unchecked : 'The disc reads back properly.'] : [], ['== Done']));
        speedWorked(s.burnMaker, b.speed);  // this drive starts at this speed next time
        s.roundDrives.forEach(function () { r.results.push({ speed: b.speed, checked: b.check && !unchecked, unchecked: unchecked }); });
        r.burned = r.results.length;
        var next = r.results.length + r.skipped + 1;
        if (next <= r.copies) { r.copy = next; usedUp(); askForDisc(); emit(); return; }
        finishRun();
      }
    }

    /* A pretend burn log, like the one Python writes (see burnlog.py), for Copy details. */
    function burnLog(outcome) {
      var b = s.burn || {}, lines = [
        'BurnIT (browser preview) — nothing was really burned',
        s.image ? 'Disc image: ' + s.image.name + ' (' + megabytes(s.image.bytes) + '), burned as it is'
          : 'Disc: “' + s.disc.name + '”, ' + (s.disc.mode === 'audio' ? 'an audio CD' : 'an MP3 CD'),
        'Drive: DVD-RW drive (pretend) (id ' + (b.drive || 'D:') + '), holding a blank disc' + (s.burnMaker ? ', made by ' + s.burnMaker : ''),
        'Speed for this drive: ' + (b.speed || settings.burn_speed),
        'Settings: speed ' + settings.burn_speed + ', check after burning ' + (settings.verify ? 'on' : 'off') + ', eject ' + (settings.eject ? 'on' : 'off') +
          ', song names (CD-Text) ' + (s.disc.mode !== 'audio' ? 'not on an MP3 CD' : settings.cd_text ? 'on' : 'off'),
        s.burning.length + ' tracks:'
      ];
      s.disc.tracks.filter(function (t) { return s.burning.indexOf(t.id) >= 0; }).forEach(function (t, i) {
        lines.push('  ' + (i + 1) + '. ' + t.title + (t.artist ? ' – ' + t.artist : '') + '  ' + B.fmt(t.duration));
      });
      var text = s.disc.mode === 'audio' && settings.cd_text && !s.image;
      if (s.image) { lines.pop(); }  // no tracks: the image is burned as it is
      lines.push('== Burning at speed ' + (b.speed || settings.burn_speed),
        '   | $ demo-burner -v dev=D: ' + (s.image ? '-data ' + s.image.name : (text ? '-dao -useinfo -text ' : '') + '-pad -audio') + ' (pretend)');
      if (text) { lines.push('   | CD-Text: “' + s.disc.name + '”, with names for ' + s.burning.length + ' tracks'); }
      lines.push.apply(lines, outcome);
      s.burnLog = lines.join('\n') + '\n';
    }

    function failBurn(message, afterBurn) {
      burnLog(afterBurn
        ? ['   | Fixating...', '   | (it ended with exit code 0)', '== Finishing', '== Checking the disc', '   | $ cdparanoia -Q (pretend)',
           '== Failed checking the disc: ' + message]
        : ['   | Errno: 5 (Input/output error), write_g1 scsi sendcmd: no error', '   | (it ended with exit code 255)', '== Failed: ' + message]);
      var b = s.burn || {}, written = b.written || 0, number = s.spans.length;
      for (var i = 0; i < s.spans.length; i++) { if (written < s.spans[i].end) { number = i + 1; break; } }
      if (b.speed) { speedFailed(s.burnMaker, b.speed); }  // next time it starts a step slower
      s.failure = { percent: b.total ? Math.floor(100 * written / b.total) : 0, track_number: number, written: written, total: b.total || 0,
                    speed: b.speed, drive: b.drive, message: message, before_burn: false, after_burn: !!afterBurn,
                    copy: s.run ? s.run.copy : 1, copies: s.run ? s.run.copies : 1 };
      s.phase = 'burn_failed'; s.burn = null; s.spans = []; stopBurn = null;
      if (s.run && s.run.copies > 1) { s.run.choosing = true; } else { s.run = null; s.copies = 1; }  // try again, skip it or stop
      emit();
    }

    function runTools(action) {
      s.toolsBusy = true;
      var i = 0, step = 0, steps = action === 'install' ? 12 : 5, label = action === 'install' ? 'downloading' : 'updating';
      var timer = setInterval(function () {
        var tool = s.tools[i];
        if (step === 0) { tool.status = label; tool.progress = 0; }
        step += 1;
        tool.progress = step / steps;
        if (step >= steps) { tool.status = 'ready'; tool.progress = 1; tool.version = 'preview'; i += 1; step = 0; }
        if (i >= s.tools.length) {
          clearInterval(timer);
          s.toolsBusy = false;
          if (action === 'install') {
            settings.setup_done = true; s.setupComplete = true;
            if (s.phase === 'setup') { emit(); } else { notify('All set: the download engine is ready.'); }
          } else {
            notify('The download engine is up to date.');
          }
          return;
        }
        emit();
      }, 90);
    }

    /* ---------- commands (same names and answers as burnit/api.py) ---------- */
    var api = {
      get_state: function () { return snapshot(); },

      add_link: function (url) {
        url = String(url || '').trim();
        if (!url) { return refuse('Paste a YouTube link first.'); }
        if (!isYouTube(url)) { return refuse('That doesn’t look like a YouTube link.'); }
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        var v = safeKey(videoId(url));
        if (s.disc.tracks.some(function (t) { return t.url === url || (v && t.key === v); })) { return refuse('That song is already on this disc.'); }
        var t = makeTrack(url);
        s.disc.tracks.push(t);
        emit();
        resolve(t.id);
        return ok({ id: t.id });
      },
      // The file picker: the preview pretends two songs were picked.
      choose_files: function () { return addFiles(['01 - Night Drive.mp3', '02 - Paper Planes.flac']); },
      // Files dropped on the window (in the app, Python gets these with their full paths).
      drop_files: function (names) { return addFiles(names); },
      remove_track: function (id) {
        if (s.phase === 'burning') { return refuse('The tracks can’t change while the disc is burning.'); }
        var t = find(id);
        if (!t) { return refuse('That track is already gone.'); }
        s.disc.tracks.splice(s.disc.tracks.indexOf(t), 1);
        // Like Python: its audio goes too, unless another track or a library disc still uses it.
        var used = s.disc.tracks.some(function (x) { return x.key === t.key; }) ||
          library.some(function (e) { return e.tracks.some(function (x) { return x.key === t.key; }); });
        if (!used) { delete audioKeys[t.key]; }
        emit();
        return ok();
      },
      move_track: function (id, to) {
        if (s.phase === 'burning') { return refuse('The tracks can’t change while the disc is burning.'); }
        var t = find(id);
        if (!t) { return refuse('That track is already gone.'); }
        s.disc.tracks.splice(s.disc.tracks.indexOf(t), 1);
        s.disc.tracks.splice(Math.max(0, Math.min(s.disc.tracks.length, Number(to) || 0)), 0, t);
        emit();
        return ok();
      },
      rename_track: function (id, title) {
        title = String(title === null || title === undefined ? '' : title).split(/\s+/).filter(Boolean).join(' ').slice(0, 120);
        if (!title) { return refuse('Give the track a name.'); }
        var t = find(id);
        if (!t) { return refuse('That track is already gone.'); }
        t.title = title; emit();
        return ok({ title: title });
      },
      open_source: function (id) {
        var t = find(id);
        return t && isYouTube(t.url) ? ok() : refuse('This track didn’t come from YouTube.');
      },
      retry_track: function (id) {
        var t = find(id);
        if (!t || t.status !== 'error') { return refuse('There’s nothing to retry for that track.'); }
        t.error_kind = ''; t.error = '';
        if (t.source === 'disc') { t.status = 'queued'; emit(); ripAll(); return ok(); }
        if (t.source === 'file') { t.status = 'resolving'; emit(); readFiles([id]); return ok(); }  // read again
        var known = t.duration > 0;
        t.status = known ? 'queued' : 'resolving';
        emit();
        if (known) { queueDownload(id); } else { resolve(id); }
        return ok();
      },
      find_another: function (id) {
        var t = find(id);
        if (!t) { return refuse('That track is already gone.'); }
        if (t.source === 'disc') { return refuse('This one was copied off a CD, so there’s nothing to search for.'); }
        if (t.source === 'file') { return refuse('This one is a file from your computer, so there’s nothing to search for.'); }
        if (t.status !== 'error') { return refuse('That track is fine now, or another copy is already being looked for.'); }
        if (!t.title || t.title === t.url) { return refuse('There’s no song name to search for, so remove this one instead.'); }
        var length = t.duration;
        t.status = 'resolving'; t.error_kind = ''; t.error = '';
        emit();
        setTimeout(function () {
          var cur = find(id);
          if (!cur) { return; }
          var key = 'alt' + (hash(cur.title) % 100000);
          apply(cur, { url: 'https://www.youtube.com/watch?v=' + key, title: cur.title, artist: cur.artist, duration: length + 2, key: key });
          emit();
          queueDownload(id);
        }, 1000);
        return ok();
      },
      show_problems: function () {
        if (!s.disc.tracks.some(function (t) { return t.status === 'error'; })) { return refuse('Every track is fine.'); }
        if (s.phase !== 'burning') { s.phase = 'download_problems'; }
        emit();
        return ok();
      },
      set_mode: function (mode) {
        if (mode !== 'audio' && mode !== 'mp3') { return refuse('Unknown disc type.'); }
        if (s.phase === 'burning') { return refuse('The disc type can’t change while burning.'); }
        s.disc.mode = mode; emit();
        return ok();
      },
      rename_disc: function (name) {
        name = String(name || '').split(/\s+/).filter(Boolean).join(' ').slice(0, 60) || 'Untitled mix';
        s.disc.name = name; emit();
        return ok({ name: name });
      },
      new_disc: function () {
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        s.disc = { id: discId(), name: 'Untitled mix', mode: settings.default_mode, tracks: [], origin: null };
        s.phase = 'idle'; s.done = null; s.failure = null;
        emit();
        return ok();
      },
      window_visible: function () { return ok(); },
      rename_library_disc: function (id, name) {
        name = String(name || '').split(/\s+/).filter(Boolean).join(' ').slice(0, 60);
        if (!name) { return refuse('Give the disc a name.'); }
        var entry = library.filter(function (e) { return e.id === id; })[0];
        if (!entry) { return refuse('That disc isn’t in your library any more.'); }
        entry.name = name; emit();
        return ok({ name: name });
      },
      remove_library_disc: function (id) {
        var entry = library.filter(function (e) { return e.id === id; })[0];
        if (!entry) { return refuse('That disc isn’t in your library any more.'); }
        library.splice(library.indexOf(entry), 1);
        notify('Removed “' + entry.name + '” from your library.');
        return ok();
      },
      open_disc: function (id) {
        var entry = library.filter(function (e) { return e.id === id; })[0];
        if (!entry) { return refuse('That disc isn’t in your library any more.'); }
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        s.disc = { id: entry.id, name: entry.name, mode: entry.mode, tracks: [], origin: null, cover: entry.cover || '' };
        entry.tracks.forEach(function (item) {
          if (s.disc.tracks.some(function (t) { return t.url === item.url && item.url; })) { return; }
          var t = makeTrack(item.url);
          apply(t, item);
          t.source = item.source || 'youtube';
          t.path = item.path || '';
          t.status = audioKeys[t.key] ? 'ready' : 'saved';  // nothing downloads until you burn
          if (t.source === 'file' && t.status === 'saved' && !knownFiles[t.path]) {  // the file's gone
            t.status = 'error'; t.error_kind = 'missing';
            t.error = '“' + t.path.split('/').pop() + '” isn’t where it was on this computer any more. Put it back and retry, or remove this track.';
          }
          s.disc.tracks.push(t);
        });
        s.phase = 'idle'; s.done = null; s.failure = null;
        emit();
        var opened = s.disc;
        setTimeout(function () { giveArt(opened.tracks); emit(); }, 600);  // songs saved before pictures were kept get theirs
        return ok();
      },
      edit_disc: function () {
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        if (s.reading) { return refuse('Already reading the disc.'); }
        var d = drives()[0];
        if (!d) { return refuse('No CD drive found. Plug one in and try again.'); }
        if (d.media === 'none') { return refuse('Put the CD you want to edit in the drive first.'); }
        if (d.media === 'blank') { return refuse('That disc is blank, so there’s nothing on it to edit.'); }
        if (d.media === 'wrong') { return refuse('That isn’t an audio CD.'); }
        s.reading = true; emit();
        return new Promise(function (done) {
          setTimeout(function () {
            var last = s.lastBurn;
            var matched = last ? library.filter(function (e) { return e.burned_at; })[0].name : '';
            var source = last || [4, 7, 1, 12, 9].map(function (i, n) { return { title: 'Track ' + (n + 1), artist: '', duration: SAMPLES[i][2] }; });
            var fp = (hash(source.map(function (x) { return Math.round(x.duration); }).join(',')) % 1e8).toString(16);
            s.disc = { id: discId(), name: matched || 'Edited disc', mode: 'audio', origin: { drive: d.id, drive_name: d.name, matched: matched, tracks: source.length }, tracks: [] };
            source.forEach(function (x, n) {
              var t = makeTrack('');
              t.title = x.title; t.artist = x.artist; t.duration = x.duration; t.source = 'disc'; t.disc_track = n + 1;
              t.key = 'cd-' + fp + '-' + ('0' + (n + 1)).slice(-2);
              t.status = audioKeys[t.key] ? 'ready' : 'queued';
              s.disc.tracks.push(t);
            });
            s.phase = 'idle'; s.done = null; s.failure = null; s.reading = false;
            emit();
            ripAll();
            done(ok({ tracks: source.length, matched: matched }));
          }, 700);
        });
      },
      start_burn: function (skipFailed) {
        if (s.phase === 'burning') { return refuse('Already burning.'); }
        var sum = summarize().summary;
        if (sum.count === 0 && sum.waiting === 0 && !sum.failed) { return refuse('Add some tracks first.'); }
        if (sum.count === 0 && sum.waiting === 0 && skipFailed === true) { return refuse('Every track has a problem, so there’s nothing to burn yet.'); }
        if (sum.over) { return refuse('These tracks are too long for one disc.'); }
        s.image = null;  // the disc's music now, not a disc image
        var step;
        if (sum.failed && skipFailed !== true) { s.phase = 'download_problems'; step = 'problems'; }
        else { s.skipFailed = skipFailed === true; queueSaved(); step = checkDiscAndBegin(); }
        emit();
        return ok({ step: step });
      },
      continue_burn: function () {
        if (s.phase !== 'no_disc') { return refuse('Nothing is waiting for a disc.'); }
        burners().forEach(function (d) { setMedia(d.id, 'blank'); });  // every picked burner's tray closes
        var step = checkDiscAndBegin(true);
        emit();
        return ok({ step: step });
      },
      erase_and_burn: function () { return refuse('Only a CD-RW can be wiped.'); },
      refresh_drives: function () { emit(); return ok(); },
      retry_burn: function (speed) {
        if (s.phase !== 'burn_failed') { return refuse('There’s no failed burn to retry.'); }
        if (CHOICES.burn_speed.indexOf(speed) >= 0) { chooseSpeed(s.burnMaker, speed); }
        if (s.run && s.run.choosing) { askForDisc(); emit(); return ok({ step: 'no_disc' }); }  // this copy, on a new disc
        s.failure = null;
        var step = checkDiscAndBegin();
        emit();
        return ok({ step: step });
      },
      skip_copy: function () {
        if (s.phase !== 'burn_failed' || !s.run || !s.run.choosing) { return refuse('There’s no copy to skip.'); }
        s.run.skipped += s.run.round || 1;
        var next = s.run.results.length + s.run.skipped + 1;
        if (next <= s.run.copies) { s.run.copy = next; askForDisc(); emit(); } else { finishRun(); }
        return ok();
      },
      stop_copies: function () {
        if (!s.run || !(s.run.choosing || s.run.waiting)) { return refuse('No copies are waiting.'); }
        finishRun();
        return ok();
      },
      choose_drive: function (choice) {
        if (s.phase === 'burning' || s.run) { return refuse('Wait for this burn to finish first.'); }
        var ids = drives().map(function (d) { return d.id; });
        if (choice === 'all') {
          if (ids.length < 2) { return refuse('There’s only one burner.'); }
          s.copies = Math.max(s.copies, Math.min(ids.length, MAX_COPIES));  // a disc in each, to start with
        } else if (ids.indexOf(choice) < 0) { return refuse('That burner isn’t connected any more.'); }
        s.driveChoice = choice;
        emit();
        return ok();
      },
      set_copies: function (count) {
        count = Number(count);
        if (!(count >= 1 && count <= MAX_COPIES && Math.floor(count) === count)) { return refuse('Make between 1 and ' + MAX_COPIES + ' copies.'); }
        if (s.run) { return refuse('Wait for these copies to finish first.'); }
        s.copies = count; emit();
        return ok();
      },
      burn_more: function (count) {
        count = Number(count);
        if (!(count >= 1 && count <= MAX_COPIES && Math.floor(count) === count)) { return refuse('Make between 1 and ' + MAX_COPIES + ' copies.'); }
        if (s.phase !== 'done' || s.run) { return refuse('There’s no finished disc to copy.'); }
        s.phase = 'idle'; s.done = null; s.copies = count;
        if (s.image) { var again = checkDiscAndBegin(); emit(); return ok({ step: again }); }  // the same disc image again
        return api.start_burn(false);
      },
      // The file picker: the preview pretends an .iso was picked.
      burn_image: function () {
        if (s.phase === 'burning' || s.run) { return refuse('Wait for this burn to finish first.'); }
        var bytes = 512 * 1048576;
        s.image = { name: 'Linux installer.iso', bytes: bytes, seconds: bytes / 2048 / 75 };
        s.phase = 'idle'; s.done = null; s.failure = null;
        var step = checkDiscAndBegin();
        if (step === 'too_small') { s.image = null; }
        emit();
        return ok({ step: step });
      },
      burn_log: function () {
        return s.burnLog ? ok({ text: s.burnLog }) : refuse('There’s no burn to show details of yet.');
      },
      set_drive_speed: function (speed) {
        if (CHOICES.burn_speed.indexOf(speed) < 0) { return refuse('That isn’t a burn speed.'); }
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        chooseSpeed(burners()[0].maker, speed);
        emit();
        return ok();
      },
      cancel_burn: function () {
        if (s.phase !== 'burning' || !stopBurn) { return refuse('Nothing is burning.'); }
        var stop = stopBurn; stopBurn = null; stop();
        return ok();
      },
      dismiss: function () {
        if (s.run && (s.run.waiting || s.run.choosing)) { finishRun(false, true); }  // leaving stops the copies
        if (['done', 'no_disc', 'download_problems', 'burn_failed'].indexOf(s.phase) >= 0) { s.phase = 'idle'; s.done = null; s.failure = null; s.image = null; }
        emit();
        return ok();
      },
      export_folder: function () {
        var ready = s.disc.tracks.filter(function (t) { return t.status === 'ready'; }).length;
        if (!ready) { return refuse('No tracks are ready to save yet.'); }
        notify('Preview: ' + ready + ' WAV files and a track list would be saved to a folder you pick.');
        return ok();
      },
      export_image: function () {
        var ready = s.disc.tracks.filter(function (t) { return t.status === 'ready'; }).length;
        if (s.disc.mode === 'mp3') { return refuse('Disc images are for audio CDs. Switch to Audio CD to save one.'); }
        if (!ready) { return refuse('No tracks are ready to save yet.'); }
        if (ready > MAX_TRACKS) { return refuse('A disc image holds at most ' + MAX_TRACKS + ' tracks. Remove ' + (ready - MAX_TRACKS) + ' to save one.'); }
        notify('Preview: a disc image of ' + B.plural(ready, 'track') + ' (a .cue and a .bin) would be saved where you pick.');
        return ok();
      },
      choose_cover: function (which) {
        var id = coverOf(which);
        if (!id) { return refuse(which === 'done' ? 'There’s no finished disc to give a cover.' : 'BurnIT doesn’t know which disc that cover is for.'); }
        showCover(id, 'v' + Date.now().toString(16));
        notify('Your picture is the disc’s cover now. (Preview: the real app opens your file picker for it.)');
        return ok();
      },
      remove_cover: function (which) {
        var id = coverOf(which);
        if (!id) { return refuse(which === 'done' ? 'There’s no finished disc to give a cover.' : 'BurnIT doesn’t know which disc that cover is for.'); }
        showCover(id, '');
        notify('The cover is made from the songs’ pictures again.');
        return ok();
      },
      save_cover: function (png, which) {
        var why = coverProblem(which, 'save a cover');
        if (why) { return refuse(why); }
        if (!/^data:image\/png;base64,/.test(String(png || ''))) { return refuse('The cover didn’t come through. Try once more.'); }
        notify('Preview: the cover would be saved as a PNG picture where you pick.');
        return ok();
      },
      print_insert: function (png, which) {
        var why = coverProblem(which, 'print an insert');
        if (why) { return refuse(why); }
        if (!/^data:image\/png;base64,/.test(String(png || ''))) { return refuse('The cover didn’t come through. Try once more.'); }
        notify('Preview: the case insert would open in your web browser, ready to print.');
        return ok();
      },
      save_disc: function () {
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        var kept = s.disc.tracks.filter(function (t) { return t.status !== 'error'; });
        if (!kept.length) { return refuse('Add some tracks first.'); }
        var id = keepAs(s.disc.id), again = id === s.disc.id && library.some(function (e) { return e.id === id; });
        var total = kept.reduce(function (n, t) { return n + t.duration + (s.disc.mode === 'audio' && t.duration > 0 ? GAP : 0); }, 0);
        keep(id, kept.map(libraryTrack), total, false);
        s.disc.id = id;
        var left = s.disc.tracks.length - kept.length;
        notify((again ? 'Updated “' + s.disc.name + '” in your library.' : 'Saved “' + s.disc.name + '” to your library, to burn later.') +
               (left ? ' Left out ' + B.plural(left, 'track') + ' with ' + (left > 1 ? 'problems.' : 'a problem.') : ''));
        return ok();
      },
      finish_setup: function () { if (s.phase === 'setup') { s.phase = 'idle'; } emit(); return ok(); },
      update_engine: function () {
        if (s.toolsBusy) { return refuse('The download engine is already updating.'); }
        runTools('update');
        return ok();
      },
      save_setting: function (key, value) {
        if (!(key in settings)) { return refuse('Unknown setting: ' + key); }
        var good = CHOICES[key] ? CHOICES[key].indexOf(value) >= 0 : typeof value === typeof settings[key];
        if (!good) { return refuse('Bad value for ' + key); }
        settings[key] = value;
        if (key === 'default_mode' && !s.disc.tracks.length) { s.disc.mode = value; }
        emit();
        return ok();
      },
      open_data_folder: function () { notify('Preview: this opens the library folder in the real app.'); return ok(); },
      clear_cache: function () {
        if (s.phase === 'burning') { return refuse('Wait for this burn to finish first.'); }
        if (s.disc.tracks.some(function (t) { return t.status === 'downloading' || t.status === 'ripping'; })) {
          return refuse('Wait for the songs that are downloading or copying to finish first.');
        }
        var keep = {};
        s.disc.tracks.forEach(function (t) { keep[t.key] = true; });
        Object.keys(audioKeys).forEach(function (k) { if (!keep[k]) { delete audioKeys[k]; } });
        // As Python: the songs' pictures go too, but the library's discs keep theirs
        library.forEach(function (e) { e.tracks.forEach(function (t) { keep[t.key] = true; }); });
        Object.keys(artKeys).forEach(function (k) { if (!keep[k]) { delete artKeys[k]; } });
        notify('Cleared the downloaded audio. This disc’s tracks were kept.');
        return ok();
      }
    };

    runTools('install');

    return {
      kind: 'mock',
      call: function (name) {
        var args = Array.prototype.slice.call(arguments, 1);
        if (typeof api[name] !== 'function') { return Promise.reject(new Error('No command called ' + name)); }
        return Promise.resolve(api[name].apply(null, args));
      },
      onState: function (cb) { listeners.push(cb); }
    };
  };
})(window.BurnIT);
