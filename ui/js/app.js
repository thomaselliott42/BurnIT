/* The app shell: connects to Python, draws the right screen and turns clicks into commands.

   Python decides the "phase" (setup, burning, done, problems...). When nothing special is
   happening the user moves freely between Library, Burn and Settings. */
(function (B) {
  'use strict';

  var root = document.getElementById('screen');
  var app = document.getElementById('app');
  var toastEl = document.getElementById('toast');
  var engineDot = document.getElementById('engine-dot');
  var engineText = document.getElementById('engine-text');

  var COVER_PIXELS = 1200;  // the saved cover, across: about 250 dpi on a 12 cm case insert
  var PHASE_SCREEN = {
    setup: 'setup', burning: 'burning', done: 'done', no_disc: 'nodisc',
    download_problems: 'problems', burn_failed: 'burnfailed'
  };

  var bridge = null;
  var state = null;
  var previous = null;
  var ui = {
    screen: 'library', current: null, addError: '', confirmCancel: false, problemIds: [], retrySpeed: '8',
    lastNotice: 0, toastTimer: null, playing: null, renaming: null, editing: false,
    renamingLib: null, removingLib: null  // the library disc being renamed, or asked about removing
  };

  function screenName() { return PHASE_SCREEN[state.phase] || ui.screen; }

  /* ---------- drawing ---------- */
  function enter(name) {
    if (name === 'burning') { ui.confirmCancel = false; }
    if (name === 'burnfailed') {
      ui.retrySpeed = state.failure && state.failure.speed ? B.screens.helpers.slower(state.failure.speed) : '8';
      // Fetched now, so Copy details can copy straight away: a copy has to happen in the click itself.
      ui.burnLog = '';
      send('burn_log', [], true).then(function (r) { ui.burnLog = r.ok ? r.text : ''; });
    }
    if (name === 'problems') { ui.problemIds = []; }
    if (name !== 'burn') { ui.renaming = null; ui.addError = ''; }
    if (name !== 'library') { ui.renamingLib = ui.removingLib = null; }
    if (name === 'burning' || name === 'done') { B.listen.stop(); }
  }

  function render() {
    if (!state) { return; }
    var name = screenName();
    var screen = B.screens[name];
    if (name === 'problems') {
      state.disc.tracks.forEach(function (t) {
        if (t.status === 'error' && ui.problemIds.indexOf(t.id) < 0) { ui.problemIds.push(t.id); }
      });
    }
    var fresh = name !== ui.current;
    var keepY = fresh ? null : window.scrollY;
    if (fresh) {
      enter(name);
      if (name === 'problems') {
        ui.problemIds = state.disc.tracks.filter(function (t) { return t.status === 'error'; }).map(function (t) { return t.id; });
      }
      root.innerHTML = screen.shell(state, ui);
      ui.current = name;
    }
    root.querySelectorAll('[data-region]').forEach(function (el) {
      var fn = screen.regions && screen.regions[el.getAttribute('data-region')];
      if (!fn) { return; }
      // Never redraw under someone who's typing (renaming a track, say); catch up after.
      if (el.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') { return; }
      // Nor under a press: the button would be gone before its click lands. Drawn on release.
      if (el === pressed) { return; }
      var html = fn(state, ui);
      if (el._html !== html) {
        var had = el.contains(document.activeElement) ? focusMark(el, document.activeElement) : null;
        el.innerHTML = html;
        el._html = html;
        if (had) { refocus(el, had); }
      }
    });
    // A question that just appeared (remove this disc? cancel the burn?) gets the keyboard.
    root.querySelectorAll('[role=alertdialog]').forEach(function (dlg) {
      if (dlg._asked) { return; }
      dlg._asked = true;
      var first = dlg.querySelector('button');
      if (first) { first.focus({ preventScroll: true }); }
    });
    root.querySelectorAll('[data-bind]').forEach(function (el) {
      var spec = bindFor(screen, el.getAttribute('data-bind'));
      if (spec) { apply(el, spec); }
    });
    frame(name, screen);
    B.spin.attach(root);
    // Safari's engine (the Mac app's window) loses the scroll position when the track list,
    // which sits in a container query, is redrawn: removing a track jumped the page up.
    // Put it back before anything is drawn.
    if (keepY !== null && window.scrollY !== keepY) { window.scrollTo(0, keepY); }
    B.discMusic.update(discSongs(name), state.settings.disc_music && !reduceMotion(), !!ui.playing);
    if (fresh) {
      // Only after the switches and fields are filled in, so nothing animates into place.
      window.scrollTo(0, 0);
      var heading = root.querySelector('h1');
      if (heading) { heading.setAttribute('tabindex', '-1'); heading.focus({ preventScroll: true }); }
    }
    if (ui.renaming || ui.renamingLib) {
      var field = root.querySelector(ui.renaming ? '[data-input="trackTitle"]' : '[data-input="libraryName"]');
      if (field && document.activeElement !== field && !field._focused) { field._focused = true; field.focus(); field.select(); }
    }
  }

  /* Keyboard focus survives a region being redrawn: the same button (the same action on the
     same track) gets it back, or its neighbour if that one went (a removed track, say). */
  var FOCUSABLE = 'button:not([disabled]), input, select, a[href], [tabindex]';
  function focusMark(region, el) {
    var all = Array.prototype.slice.call(region.querySelectorAll(FOCUSABLE));
    var action = el.getAttribute('data-action'), id = el.getAttribute('data-id');
    var same = all.filter(function (x) { return x.getAttribute('data-action') === action && x.getAttribute('data-id') === id; });
    return { action: action, id: id, nth: same.indexOf(el), index: all.indexOf(el) };
  }
  function refocus(region, mark) {
    var all = Array.prototype.slice.call(region.querySelectorAll(FOCUSABLE));
    var same = all.filter(function (x) { return x.getAttribute('data-action') === mark.action && x.getAttribute('data-id') === mark.id; });
    var el = same[Math.max(0, Math.min(same.length - 1, mark.nth))] || all[Math.min(all.length - 1, mark.index)];
    if (el) { el.focus({ preventScroll: true }); }
  }

  /* The region a pointer is pressed in isn't redrawn until it's let go (see render). */
  var pressed = null;
  document.addEventListener('pointerdown', function (e) {
    pressed = e.target && e.target.closest ? e.target.closest('[data-region]') : null;
  }, true);
  function released() {
    if (!pressed) { return; }
    pressed = null;
    setTimeout(render, 0);  // after the click has landed
  }
  document.addEventListener('pointerup', released, true);
  document.addEventListener('pointercancel', released, true);

  /* The songs the disc on this screen can play while it turns by itself, in disc order. */
  function discSongs(name) {
    var tracks = [];
    if (name === 'burn') {
      tracks = state.disc.tracks.filter(function (t) { return t.fits && t.start !== null; });
    } else if (name === 'done' && state.done) {
      tracks = doneTracks();
    }
    return tracks.filter(function (t) { return t.key && t.has_audio; })
      .map(function (t) { return { key: t.key, length: Number(t.duration) || 0 }; });
  }

  /* The Done screen's songs, and whether their audio is still here (it's the disc being made's). */
  function doneTracks() {
    return state.done.tracks.map(function (x) {
      var live = state.disc.tracks.filter(function (d) { return d.key === x.key; })[0];
      return { key: x.key, duration: x.duration, title: x.title, has_audio: live ? live.has_audio : false };
    });
  }

  function bindFor(screen, name) {
    var fn = screen.binds && screen.binds[name];
    if (fn) { return fn(state, ui); }
    var m = /^set_(.+)$/.exec(name);
    if (m) { return { checked: !!state.settings[m[1]] }; }
    m = /^val_(.+)$/.exec(name);
    if (m) { return { value: String(state.settings[m[1]]) }; }
    m = /^pick_([a-z_]+)__(.+)$/.exec(name);
    if (m) { return { attrs: { 'aria-pressed': String(String(state.settings[m[1]]) === m[2]) } }; }
    return null;
  }

  function apply(el, spec) {
    if ('text' in spec && el.textContent !== spec.text) { el.textContent = spec.text; }
    if ('value' in spec && document.activeElement !== el && el.value !== spec.value) { el.value = spec.value; }
    if ('checked' in spec && el.checked !== spec.checked) { el.checked = spec.checked; }
    if ('disabled' in spec) { el.disabled = !!spec.disabled; }
    if ('hidden' in spec) { el.hidden = !!spec.hidden; }
    if (spec.attrs) {
      Object.keys(spec.attrs).forEach(function (k) {
        if (el.getAttribute(k) !== spec.attrs[k]) { el.setAttribute(k, spec.attrs[k]); }
      });
    }
    if (spec.style) {
      Object.keys(spec.style).forEach(function (k) {
        if (el._style === undefined) { el._style = {}; }
        if (el._style[k] !== spec.style[k]) { el.style[k] = spec.style[k]; el._style[k] = spec.style[k]; }
      });
    }
    if (spec.toggle) {
      Object.keys(spec.toggle).forEach(function (k) { el.classList.toggle(k, !!spec.toggle[k]); });
    }
  }

  function reduceMotion() {
    return !state.settings.animations || (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  function frame(name, screen) {
    var burning = state.phase === 'burning';
    app.classList.toggle('is-setup', name === 'setup');
    app.classList.toggle('is-busy', burning);
    app.classList.toggle('no-motion', !state.settings.animations);
    B.spin.calm(reduceMotion());
    document.documentElement.style.setProperty('--accent', state.settings.accent);
    document.querySelectorAll('[data-nav]').forEach(function (b) {
      if (screen.nav === b.getAttribute('data-nav')) { b.setAttribute('aria-current', 'page'); } else { b.removeAttribute('aria-current'); }
      b.disabled = burning;
    });
    var tools = (state.tools || []).filter(function (t) { return !t.optional && t.id !== 'burner'; });
    var busy = tools.some(function (t) { return t.status === 'downloading' || t.status === 'updating'; });
    var ready = tools.length > 0 && tools.every(function (t) { return t.status === 'ready'; });
    engineText.textContent = busy ? 'Updating download engine…' : (ready ? 'Download engine up to date' : 'Download engine not set up');
    engineDot.className = 'dot' + (busy ? ' busy' : (ready ? '' : ' off'));
    document.title = 'BurnIT · ' + (screen.title || '');
    var n = state.notice;
    if (n && n.id !== ui.lastNotice) { ui.lastNotice = n.id; toast(n.text, n.tone); }
  }

  /* Put text on the clipboard, then say so (said), or that it couldn't (failed). The clipboard
     API where there is one; otherwise, or if it says no, the old way, from a hidden text box.
     Both need a click to be happening. */
  function copyText(text, said, failed) {
    function after(done) { toast(done ? said : failed, done ? '' : 'error'); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { after(true); }, function () { after(copyOld(text)); });
      return;
    }
    after(copyOld(text));
  }
  function copyOld(text) {
    var box = document.createElement('textarea');
    box.value = text;
    box.setAttribute('readonly', '');
    box.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.appendChild(box);
    box.select();
    var done = false;
    try { done = document.execCommand('copy'); } catch (e) { done = false; }
    box.remove();
    return done;
  }

  function toast(text, tone) {
    if (!text) { return; }
    toastEl.textContent = text;
    toastEl.className = 'toast' + (tone === 'error' ? ' error' : '');
    toastEl.hidden = false;
    if (tone === 'error') { B.sound.play('error'); }
    clearTimeout(ui.toastTimer);
    // Long enough to read: a long message (the songs a folder skipped, say) stays longer
    ui.toastTimer = setTimeout(function () { toastEl.hidden = true; }, Math.min(12000, Math.max(4500, 60 * text.length)));
  }

  /* ---------- sound that follows the state ---------- */
  function soundtrack(prev, next) {
    B.audio.configure({ sounds: next.settings.sounds, spinSound: next.settings.spin_sound, media: next.media });
    var b = next.burn, step = next.phase === 'burning' && b ? b.step : '';
    B.spin.burning = step === 'burn' || step === 'finalise' || step === 'erase';

    // The laser hums while it writes.
    if (step === 'burn' && next.settings.sounds) {
      B.sound.laser.start();
      B.sound.laser.set(b.total ? b.written / b.total : 0);
    } else {
      B.sound.laser.stop();
    }

    // A taste of each song as the laser reaches it.
    if (step === 'burn' && next.settings.burn_preview && b.current_key) {
      var t = next.disc.tracks.filter(function (x) { return x.id === b.current_id; })[0];
      B.preview.play(b.current_key, t ? t.title : b.current_key);
    } else if (step !== 'burn' || !next.settings.burn_preview) {
      B.preview.stop();
    }

    if (!prev) { return; }
    if (next.phase === 'done' && prev.phase !== 'done') { B.sound.play('ding'); }
    if (next.phase === 'burn_failed' && prev.phase !== 'burn_failed') { B.sound.play('error'); }
    var before = {};
    prev.disc.tracks.forEach(function (x) { before[x.id] = x.status; });
    var landed = next.disc.tracks.some(function (x) {
      return x.status === 'ready' && before[x.id] && before[x.id] !== 'ready' && before[x.id] !== 'saved';
    });
    if (landed && next.phase !== 'burning') { B.sound.play('ready'); }
    var known = {};
    prev.disc.tracks.forEach(function (x) { known[x.id] = true; });
    var arrived = next.disc.tracks.some(function (x) { return !known[x.id] && x.source === 'file'; });
    if (arrived && ui.droppedAt && Date.now() - ui.droppedAt < 5000) { ui.droppedAt = 0; B.sound.play('pop'); }
    if (ui.playing && !next.disc.tracks.some(function (x) { return x.id === ui.playing; })) { B.listen.stop(); }
  }

  /* While a track plays, its little progress bar keeps up. Nothing runs when nothing plays. */
  var ticking = false;
  function tick() {
    if (!ui.playing && !ui.discKey) { ticking = false; return; }
    var bar = root.querySelector('[data-play-bar]'), pos = ui.playing ? B.listen.position() : null;
    if (!ui.playing && state) {  // the disc's own music: how far into its song
      var now = B.discMusic.position(), t = now && state.disc.tracks.filter(function (x) { return x.key === now.key; })[0];
      pos = t ? { at: now.at, of: Number(t.duration) || 0 } : null;
    }
    if (bar && pos && pos.of) { bar.style.width = Math.min(100, 100 * pos.at / pos.of).toFixed(1) + '%'; }
    requestAnimationFrame(tick);
  }
  function ticker() { if ((ui.playing || ui.discKey) && !ticking) { ticking = true; requestAnimationFrame(tick); } }

  B.listen.onchange(function (id) {
    ui.playing = id;
    render();
    ticker();
  });
  // The track list shows which of the disc's songs its music is playing, and can pause it.
  B.discMusic.onchange(function (key) {
    ui.discKey = key;
    render();
    ticker();
  });

  /* What's playing now, {key, at}: a single song (B.listen), or the disc's own music. */
  function nowPlaying() {
    if (ui.playing) {
      var t = trackById(ui.playing), p = B.listen.position();
      return t && p ? { key: t.key, at: p.at } : null;
    }
    return B.discMusic.position();
  }

  /* Play one of the Burn screen's songs. One that's on the disc plays from the disc, like a CD
     player: from the start of that song, on through the ones after it. The browser preview has
     no songs to stream, and one that won't fit isn't on the disc: those play on their own. */
  function playFrom(t) {
    B.listen.stop();
    if (B.audio.hasServer() && discSongs('burn').some(function (x) { return x.key === t.key; })) {
      B.discMusic.jump(t.key, 0);
      return;
    }
    B.listen.toggle(t.id, t.key, t.title, t.duration);
  }

  /* The Burn screen's disc: the songs on it, in order, with where each starts and ends. */
  function songsOnDisc() {
    return state.disc.tracks.filter(function (x) { return x.fits && x.start !== null && x.key; });
  }

  /* The song at t seconds into the Burn screen's disc, or in the 2-second gap after it. */
  function songAt(onDisc, t) {
    return onDisc.filter(function (x) { return x.start <= t && t < x.end; })[0] ||
      onDisc.filter(function (x) { return x.end <= t && t < x.end + 2; })[0];
  }

  /* A click on the Burn screen's disc plays the song where it was clicked, from its start. */
  B.spin.click = function (el, dist) {
    if (!state || el.getAttribute('data-spin') !== 'capacity' || screenName() !== 'burn') { return; }
    var r = dist * 100;
    if (r < B.disc.INNER) { return; }  // the clear middle: no song there
    var found = songAt(songsOnDisc(), B.disc.timeAt(r, state.capacity.capacity));
    if (found && B.screens.helpers.audible(state, found)) { playFrom(found); }
  };

  /* ---------- where the music is on each disc, for scratching ---------- */
  function onTrackAt(tracks, t, gap) {
    var at = 0;
    for (var i = 0; i < tracks.length; i++) {
      var len = Number(tracks[i].duration) || 0;
      if (t < at + len) { return { track: tracks[i], offset: t - at }; }
      at += len + gap;
      if (t < at) { return { track: tracks[i], offset: Math.max(0, len - 0.5) }; }
    }
    return tracks.length ? { track: tracks[tracks.length - 1], offset: 0 } : null;
  }

  function heard(track) {
    if (!track || !track.key) { return false; }
    if (track.has_audio) { return true; }
    if (state.media) { return false; }
    // Browser preview: a track on the current disc that's "downloaded" has a made-up tune.
    return state.disc.tracks.some(function (t) { return t.key === track.key && t.status === 'ready'; });
  }

  B.spin.source = function (el, dist) {
    if (!state) { return null; }
    // Pressed in the clear middle, the music is where it would be at the very start (the
    // grooves start there). A disc with no music makes the spin sound wherever it's held.
    var kind = el.getAttribute('data-spin'), r = dist * 100, hit = null;
    if (kind === 'capacity') {
      // Only songs that will be on the CD: one that runs past the edge is drawn there, but won't be burned.
      var onDisc = songsOnDisc();
      if (!onDisc.length) { return null; }
      // Held, the disc scratches from wherever its music is now, not from where the hand landed
      // (a click plays the song there instead: see B.spin.click). Before anything has played,
      // from the start. The needle runs on through every song on the disc (see audio.js), so
      // turning it goes from one to the next.
      var last = onDisc[onDisc.length - 1], now = nowPlaying();
      var playing = now && onDisc.filter(function (x) { return x.key === now.key; })[0];
      var t = playing ? playing.start + Math.max(0, Math.min(now.at, Number(playing.duration) || 0)) : onDisc[0].start;
      t = Math.max(onDisc[0].start, Math.min(t, last.start + (Number(last.duration) || 0)));
      var line = { t: t, tracks: onDisc.map(function (x) {
        return { key: x.key, id: x.id, title: x.title || '', start: x.start, end: x.end, length: Number(x.duration) || 0,
          seed: x.title || x.key, heard: heard(x) };
      }) };
      var found = songAt(onDisc, t) || last;
      var offset = Math.max(0, Math.min(found.duration - 0.5, t - found.start));
      if (!heard(found)) { return { key: null, line: line }; }  // the spin sound here, music further along
      return { key: found.key, at: offset, seed: found.title || found.key, length: Number(found.duration) || 0, tune: false, line: line };
    } else if (kind === 'shelf') {
      var entry = state.library.filter(function (e) { return e.id === el.getAttribute('data-id'); })[0];
      if (entry) {
        hit = onTrackAt(entry.tracks, B.disc.timeAt(r, B.screens.helpers.capacityFor(entry.mode, state)), entry.mode === 'mp3' ? 0 : 2);
      }
    } else if (kind === 'done' && state.done) {
      var tracks = doneTracks();
      var gap = state.done.mode === 'mp3' ? 0 : 2;
      var total = tracks.reduce(function (n, x) { return n + (Number(x.duration) || 0) + gap; }, 0) || 1;
      hit = onTrackAt(tracks, B.disc.timeAt(r, total), gap);
    }
    if (!hit) { return null; }  // no music here: the DJ spin sound instead
    var music = heard(hit.track);
    // The demo's ready-made library discs have no audio behind them: made-up tunes stand in.
    var tune = !music && state.demo && kind === 'shelf' && !!hit.track.key;
    if (!music && !tune) { return null; }
    return { key: hit.track.key, at: hit.offset, seed: hit.track.title || hit.track.key,
      length: Number(hit.track.duration) || 0, tune: tune };
  };

  /* While the Burn screen's disc is held, show where its needle is: a ring on the disc at that
     point, the song's row lit up, and its name and time under the disc. detail is null once
     it's let go. */
  window.addEventListener('burnit:needle', function (e) { showNeedle(e.detail); });
  function showNeedle(n) {
    var id = n ? n.id : null;
    if (ui.needleId !== id) {
      ui.needleId = id;
      root.querySelectorAll('.tracks .track.skim').forEach(function (li) { li.classList.remove('skim'); });
      var badge = id ? root.querySelector('.tracks [data-id="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"]') : null;
      var row = badge && badge.closest('.track');
      if (row) { row.classList.add('skim'); }
    }
    var disc = root.querySelector('[data-spin="capacity"]'), tip = root.querySelector('[data-needle]');
    if (!disc) { return; }
    var ring = disc.querySelector('.needle');
    if (!n) {
      if (ring) { ring.remove(); }
      if (tip && tip.hasAttribute('data-was')) { tip.innerHTML = tip.getAttribute('data-was'); tip.removeAttribute('data-was'); }
      return;
    }
    if (!ring) { ring = document.createElement('div'); ring.className = 'needle'; disc.appendChild(ring); }
    var size = B.disc.radius(n.t, state.capacity.capacity);  // % of the radius, so % of the width across
    ring.style.width = ring.style.height = size.toFixed(2) + '%';
    ring.style.left = ring.style.top = (50 - size / 2).toFixed(2) + '%';
    if (tip) {
      if (!tip.hasAttribute('data-was')) { tip.setAttribute('data-was', tip.innerHTML); }
      tip.textContent = 'Track ' + n.number + ' of ' + n.count + ' · ' + (n.title || 'Untitled') + ' · ' +
        B.fmt(n.offset) + ' of ' + B.fmt(n.length);
    }
  }

  /* ---------- talking to Python ---------- */
  function send(name, args, quiet) {
    return bridge.call.apply(bridge, [name].concat(args || [])).then(function (result) {
      if (result && result.ok === false && result.message && !quiet) { toast(result.message, 'error'); }
      return result || {};
    }, function (err) {
      toast('Something went wrong: ' + (err && err.message ? err.message : err), 'error');
      return { ok: false };
    });
  }

  function navigate(to) {
    if (!state || state.phase === 'burning') { return; }
    ui.screen = to;
    if (state.phase === 'setup') { send('finish_setup'); }
    else if (PHASE_SCREEN[state.phase]) { send('dismiss'); }
    render();
  }

  function addLinks(text) {
    var links = String(text || '').split(/\s+/).filter(function (x) { return /^https?:\/\//i.test(x); });
    if (!links.length || !state) { return; }
    if (state.phase === 'burning') { toast('Wait for this burn to finish first.', 'error'); return; }
    if (screenName() !== 'burn') { navigate('burn'); }
    links.reduce(function (p, link) {
      return p.then(function () { return send('add_link', [link]).then(function (r) { if (r.ok) { B.sound.play('pop'); } }); });
    }, Promise.resolve());
  }

  function tracklistText() {
    var d = state.done;
    if (!d) { return ''; }
    return d.name + '\n' + d.tracks.map(function (t, i) {
      return (i + 1) + '. ' + t.title + (t.artist ? ' – ' + t.artist : '') + ' (' + B.fmt(t.duration) + ')';
    }).join('\n');
  }

  function trackById(id) { return state.disc.tracks.filter(function (t) { return t.id === id; })[0]; }
  B.snapshot = function () { return state; };  // for the tests: what the page is showing

  /* Renaming in place: a track on the Burn screen, or a disc in the library. */
  var RENAMES = {
    trackTitle: { flag: 'renaming', command: 'rename_track' },
    libraryName: { flag: 'renamingLib', command: 'rename_library_disc' }
  };

  function finishRename(input, save) {
    var kind = RENAMES[input.getAttribute('data-input')];
    var id = input.getAttribute('data-id'), value = input.value;
    ui[kind.flag] = null;
    input.blur();
    if (save) {
      send(kind.command, [id, value]).then(function () { render(); });
    } else {
      render();
    }
  }

  var actions = {
    go: function (el) { navigate(el.getAttribute('data-to')); },
    setMode: function (el) { send('set_mode', [el.getAttribute('data-mode')]); },
    remove: function (el) {
      if (ui.playing === el.getAttribute('data-id')) { B.listen.stop(); }
      return send('remove_track', [el.getAttribute('data-id')]).then(function (r) { if (r.ok) { B.sound.play('snip'); } });
    },
    move: function (el) { send('move_track', [el.getAttribute('data-id'), Number(el.getAttribute('data-to'))]); },
    burn: function () { return send('start_burn', [false]); },
    burnWithout: function () { return send('start_burn', [true]); },
    showProblems: function () { return send('show_problems'); },
    retry: function (el) { return send('retry_track', [el.getAttribute('data-id')]); },
    findAnother: function (el) { return send('find_another', [el.getAttribute('data-id')]); },
    updateEngine: function () { return send('update_engine'); },
    openDisc: function (el) {
      return send('open_disc', [el.getAttribute('data-id')]).then(function (r) { if (r.ok) { ui.screen = 'burn'; render(); } });
    },
    editDisc: function () {
      ui.editing = true;
      render();
      send('edit_disc').then(function (r) {
        ui.editing = false;
        if (r.ok) {
          ui.screen = 'burn';
          toast(r.matched ? 'Found “' + r.matched + '” from your library. Copying its ' + B.plural(r.tracks, 'track') + ' off the disc.'
            : 'Read ' + B.plural(r.tracks, 'track') + '. Copying them off the disc now.');
        }
        render();
      });
    },
    play: function (el) {
      var t = trackById(el.getAttribute('data-id'));
      if (!t) { return; }
      if (ui.playing === t.id) { B.listen.stop(); return; }  // playing it: pause
      if (ui.discKey && ui.discKey === t.key) { B.discMusic.pause(); return; }
      playFrom(t);
    },
    chooseFiles: function () {
      return send('choose_files').then(function (r) { if (r.ok && r.added) { B.sound.play('pop'); } });
    },
    openSource: function (el) {
      var t = trackById(el.getAttribute('data-id'));
      if (!t) { return; }
      if (bridge.kind === 'mock') { window.open(t.url, '_blank', 'noopener'); return; }
      send('open_source', [t.id]);
    },
    rename: function (el) {
      ui.renaming = el.getAttribute('data-id');
      render();
    },
    renameLibrary: function (el) { ui.renamingLib = el.getAttribute('data-id'); ui.removingLib = null; render(); },
    removeLibrary: function (el) { ui.removingLib = el.getAttribute('data-id'); ui.renamingLib = null; render(); },
    removeLibraryNo: function () { ui.removingLib = null; render(); },
    removeLibraryYes: function (el) {
      ui.removingLib = null;
      return send('remove_library_disc', [el.getAttribute('data-id')]).then(function (r) { if (r.ok) { B.sound.play('snip'); } render(); });
    },
    continueBurn: function () { B.sound.play('thunk'); return send('continue_burn'); },
    eraseBurn: function () { return send('erase_and_burn'); },
    exportFolder: function () { return send('export_folder'); },
    exportImage: function () { return send('export_image'); },
    burnImage: function () { return send('burn_image'); },
    copyLog: function () {
      function copy(text) {
        copyText(text, 'Copied. Paste it into a message to whoever’s helping.', 'Couldn’t copy the details. Try once more.');
      }
      if (ui.burnLog) { copy(ui.burnLog); return; }
      return send('burn_log', [], true).then(function (r) {  // not fetched yet: try anyway
        if (!r.ok) { toast(r.message, 'error'); return; }
        ui.burnLog = r.text;
        copy(r.text);
      });
    },
    cancelAsk: function () { ui.confirmCancel = true; render(); },
    cancelNo: function () { ui.confirmCancel = false; render(); },
    cancelYes: function () { ui.confirmCancel = false; return send('cancel_burn'); },
    retryBurn: function () { return send('retry_burn', [ui.retrySpeed]); },
    retrySlow: function () { return send('retry_burn', ['8']); },
    changeSpeed: function () {
      ui.changingSpeed = true; render();
      var pick = document.getElementById('drive-speed');
      if (pick) { pick.focus(); }
    },
    keepSpeed: function () { ui.changingSpeed = false; render(); },
    backToTracks: function () { ui.screen = 'burn'; return send('dismiss').then(render); },
    burnMore: function (el) { ui.screen = 'burn'; return send('burn_more', [Number(el.getAttribute('data-count'))]); },
    skipCopy: function () { return send('skip_copy'); },
    stopCopies: function () { return send('stop_copies'); },
    finish: function () { ui.screen = 'library'; return send('new_disc').then(render); },
    // After burning a disc image: the disc being made on the Burn screen stays as it was.
    leaveImage: function () { ui.screen = 'library'; return send('dismiss').then(render); },
    newDisc: function () { B.listen.stop(); ui.screen = 'burn'; return send('new_disc').then(render); },
    finishSetup: function () { ui.screen = 'library'; return send('finish_setup').then(render); },
    setting: function (el) {
      var value = el.getAttribute('data-value');
      send('save_setting', [el.getAttribute('data-key'), el.getAttribute('data-type') === 'int' ? Number(value) : value]);
    },
    openFolder: function () { return send('open_data_folder'); },
    clearCache: function () { B.listen.stop(); return send('clear_cache'); },
    copyTracklist: function () { copyText(tracklistText(), 'Tracklist copied.', 'Couldn’t copy the tracklist. Try once more.'); },
    // The Done screen's cover, drawn here as a picture: Python saves it, or prints it on a case insert.
    saveCover: function () { return sendCover('save_cover', 'done'); },
    printInsert: function () { return sendCover('print_insert', 'done'); },
    // Not burning it yet: the Burn screen's disc, kept for later, or its cover and case insert
    saveForLater: function () { return send('save_disc'); },
    saveDiscCover: function () { return sendCover('save_cover', 'disc'); },
    printDiscInsert: function () { return sendCover('print_insert', 'disc'); },
    // A picture of the person's own as the cover, picked in Python's file picker, or back to the songs'
    chooseCover: function () { return send('choose_cover', ['done']); },
    removeCover: function () { return send('remove_cover', ['done']); },
    chooseDiscCover: function () { return send('choose_cover', ['disc']); },
    removeDiscCover: function () { return send('remove_cover', ['disc']); }
  };

  /* A disc's cover, drawn as a PNG, for Python to save or print on a case insert: the Done
     screen's disc ('done'), or the one being made ('disc'), as the collage shows it (see
     B.disc.pictures). With no disc to draw, Python says why. */
  function sendCover(command, which) {
    var kept = state.disc.tracks.filter(function (t) { return t.status !== 'error'; });
    var d = which === 'done' ? state.done : kept.length ? Object.assign({}, state.disc, {
      colors: kept.slice(0, 4).map(function (t) { return t.color; }) }) : null;
    var png = d ? B.disc.coverImage(d.colors, d.id, COVER_PIXELS, B.disc.pictures(d)) : Promise.resolve('');
    return png.then(function (data) { return send(command, [data, which]); });
  }

  var QUIET = { play: 1, rename: 1, remove: 1, continueBurn: 1, renameLibrary: 1, removeLibraryYes: 1 };  // these make their own sounds

  /* ---------- events ---------- */
  document.addEventListener('click', function (e) {
    var el = e.target.closest('[data-action]');
    if (!el || el.disabled || !state) { return; }
    var name = el.getAttribute('data-action');
    var fn = actions[name];
    if (!fn) { return; }
    e.preventDefault();
    // A double-click sends a command once: the second waits until the first has its answer.
    var key = name + ':' + (el.getAttribute('data-id') || '');
    if (inFlight[key]) { return; }
    if (!QUIET[name]) { B.sound.play(el.closest('.seg, .swatches') ? 'tick' : 'click'); }
    var result = fn(el);
    if (result && typeof result.then === 'function') {
      inFlight[key] = true;
      var done = function () { delete inFlight[key]; };
      result.then(done, done);
    }
  });
  var inFlight = {};

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (form.getAttribute('data-form') !== 'addLink') { return; }
    e.preventDefault();
    var input = form.querySelector('input');
    var value = input.value.trim();
    // Enter pressed twice: the first is on its way, or has just added the link and emptied the box.
    if (value && ui.adding === value) { return; }
    if (!value && Date.now() - (ui.addedAt || 0) < 1500) { return; }
    ui.adding = value;
    send('add_link', [value], true).then(function (r) {
      ui.adding = null;
      if (r.ok) { input.value = ''; ui.addError = ''; ui.addedAt = Date.now(); B.sound.play('pop'); } else { ui.addError = r.message || ''; B.sound.play('error'); }
      render();
    });
  });

  document.addEventListener('input', function (e) {
    if (e.target.id === 'url' && ui.addError) { ui.addError = ''; render(); }
  });

  document.addEventListener('change', function (e) {
    var el = e.target;
    var key = el.getAttribute('data-setting');
    if (key) {
      if (el.type === 'checkbox') { B.sound.play('tick'); }
      send('save_setting', [key, el.type === 'checkbox' ? el.checked : el.value]);
      return;
    }
    var input = el.getAttribute('data-input');
    if (input === 'rename') { send('rename_disc', [el.value]); }
    if (input === 'retrySpeed') { ui.retrySpeed = el.value; B.sound.play('tick'); }
    if (input === 'copies') { B.sound.play('tick'); send('set_copies', [Number(el.value)]); }
    if (input === 'drive') { B.sound.play('tick'); send('choose_drive', [el.value]).then(render); }
    if (input === 'driveSpeed') {
      ui.changingSpeed = false;
      B.sound.play('tick');
      send('set_drive_speed', [el.value]).then(render);
    }
  });

  document.addEventListener('keydown', function (e) {
    var t = e.target, input = t.getAttribute ? t.getAttribute('data-input') : null;
    if (input === 'rename' && e.key === 'Enter') { t.blur(); }
    if (RENAMES[input]) {
      if (e.key === 'Enter') { e.preventDefault(); finishRename(t, true); }
      if (e.key === 'Escape') { e.preventDefault(); finishRename(t, false); }
    } else if (e.key === 'Escape') {  // a question on screen: the safe answer
      if (ui.removingLib) { actions.removeLibraryNo(); } else if (ui.confirmCancel) { actions.cancelNo(); } else if (ui.changingSpeed) { actions.keepSpeed(); }
    }
  });

  document.addEventListener('focusout', function (e) {
    var kind = e.target.getAttribute ? RENAMES[e.target.getAttribute('data-input')] : null;
    if (kind && ui[kind.flag]) { finishRename(e.target, true); }
  });

  /* Paste a link anywhere (outside a text box) to add it. */
  document.addEventListener('paste', function (e) {
    var t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) { return; }
    var text = e.clipboardData ? e.clipboardData.getData('text') : '';
    if (/https?:\/\//i.test(text)) { e.preventDefault(); addLinks(text); }
  });

  /* Drop a link from the browser, or music files from this computer, onto the window. */
  function dragTypes(e) { return e.dataTransfer ? Array.prototype.slice.call(e.dataTransfer.types) : []; }
  document.addEventListener('dragover', function (e) {
    var types = dragTypes(e);
    if (types.indexOf('Files') >= 0 || types.indexOf('text/uri-list') >= 0 || types.indexOf('text/plain') >= 0) {
      e.preventDefault();  // allowed here (and a dropped file never replaces the page)
      e.dataTransfer.dropEffect = 'copy';
    }
  });
  function linksIn(text) {
    return String(text || '').split('\n').filter(function (line) { return line.charAt(0) !== '#'; }).join(' ')
      .split(/\s+/).filter(function (x) { return /^https?:\/\//i.test(x); });
  }
  document.addEventListener('drop', function (e) {
    if (!e.dataTransfer) { return; }
    // A link first: one dragged from a web page can come with its picture as a file too.
    var links = linksIn(e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain'));
    if (links.length) {
      e.preventDefault();
      addLinks(links.join(' '));
      return;
    }
    if (dragTypes(e).indexOf('Files') >= 0) {
      e.preventDefault();  // a dropped file never replaces the page
      if (!state) { return; }
      // In the app, Python gets the drop with each file's full path (see main.py), adds them
      // and says if it can't. The browser preview only has names.
      if (B.inApp) {
        if (state.phase !== 'burning') { ui.droppedAt = Date.now(); if (screenName() !== 'burn') { navigate('burn'); } }
        return;
      }
      if (state.phase === 'burning') { toast('Wait for this burn to finish first.', 'error'); return; }
      if (screenName() !== 'burn') { navigate('burn'); }
      var names = Array.prototype.map.call(e.dataTransfer.files || [], function (f) { return f.name; });
      send('drop_files', [names]).then(function (r) { if (r.ok && r.added) { B.sound.play('pop'); } });
    }
    // Plain text dropped into a box goes in as usual.
  });

  /* ---------- start ---------- */
  function slow() {
    if (state) { return; }
    root.innerHTML = '<div class="page narrow"><div class="empty"><strong>Starting BurnIT…</strong>' +
      '<span>This is taking longer than usual. If it doesn’t open soon, close BurnIT and start it again.</span></div></div>';
  }

  function receive(s) {
    if (!state) { ui.lastNotice = s.notice ? s.notice.id : 0; }
    previous = state;
    state = s;
    soundtrack(previous, state);
    render();
  }

  B.connect(slow).then(function (b) {
    bridge = b;
    document.documentElement.setAttribute('data-backend', b.kind);
    b.onState(receive);
    // Python stops checking the drives while nobody can see the window.
    document.addEventListener('visibilitychange', function () {
      send('window_visible', [!document.hidden], true);
      render();  // the disc's music pauses while the window is hidden
    });
    window.addEventListener('burnit:minimized', function () { render(); });  // (Python knows already)
    return b.call('get_state');
  }).then(function (s) {
    if (!state) { receive(s); }
  }).catch(function (err) {
    root.innerHTML = '<div class="page"><p class="alert">BurnIT couldn’t start: ' + B.esc(err && err.message ? err.message : err) + '</p></div>';
  });
})(window.BurnIT);
