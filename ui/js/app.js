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
    if (name === 'burnfailed') { ui.retrySpeed = '8'; }
    if (name === 'problems') { ui.problemIds = []; }
    if (name !== 'burn') { ui.renaming = null; }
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
      var html = fn(state, ui);
      if (el._html !== html) { el.innerHTML = html; el._html = html; }
    });
    root.querySelectorAll('[data-bind]').forEach(function (el) {
      var spec = bindFor(screen, el.getAttribute('data-bind'));
      if (spec) { apply(el, spec); }
    });
    frame(name, screen);
    B.spin.attach(root);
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

  function toast(text, tone) {
    if (!text) { return; }
    toastEl.textContent = text;
    toastEl.className = 'toast' + (tone === 'error' ? ' error' : '');
    toastEl.hidden = false;
    if (tone === 'error') { B.sound.play('error'); }
    clearTimeout(ui.toastTimer);
    ui.toastTimer = setTimeout(function () { toastEl.hidden = true; }, 4500);
  }

  /* ---------- sound that follows the state ---------- */
  function soundtrack(prev, next) {
    B.audio.configure({ sounds: next.settings.sounds, media: next.media });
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
    if (ui.playing && !next.disc.tracks.some(function (x) { return x.id === ui.playing; })) { B.listen.stop(); }
  }

  /* While a track plays, its little progress bar keeps up. Nothing runs when nothing plays. */
  var ticking = false;
  function tick() {
    if (!ui.playing) { ticking = false; return; }
    var bar = root.querySelector('[data-play-bar]'), pos = B.listen.position();
    if (bar && pos && pos.of) { bar.style.width = Math.min(100, 100 * pos.at / pos.of).toFixed(1) + '%'; }
    requestAnimationFrame(tick);
  }

  B.listen.onchange(function (id) {
    ui.playing = id;
    render();
    if (id && !ticking) { ticking = true; requestAnimationFrame(tick); }
  });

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
    var kind = el.getAttribute('data-spin'), r = dist * 100, hit = null;
    if (kind === 'capacity') {
      var t = B.disc.timeAt(r, state.capacity.capacity);
      var found = state.disc.tracks.filter(function (x) { return x.start !== null && x.start <= t && t < (x.end || 0) + 2; })[0];
      if (found) { hit = { track: found, offset: Math.max(0, Math.min(found.duration - 0.5, t - found.start)) }; }
    } else if (kind === 'shelf') {
      var entry = state.library.filter(function (e) { return e.id === el.getAttribute('data-id'); })[0];
      if (entry) {
        hit = onTrackAt(entry.tracks, B.disc.timeAt(r, B.screens.helpers.capacityFor(entry.mode, state)), entry.mode === 'mp3' ? 0 : 2);
      }
    } else if (kind === 'done' && state.done) {
      var tracks = state.done.tracks.map(function (x) {
        var live = state.disc.tracks.filter(function (d) { return d.key === x.key; })[0];
        return { key: x.key, duration: x.duration, title: x.title, has_audio: live ? live.has_audio : false };
      });
      var total = tracks.reduce(function (n, x) { return n + x.duration + 2; }, 0) || 1;
      hit = onTrackAt(tracks, B.disc.timeAt(r, total), 2);
    }
    if (!hit || !heard(hit.track)) { return null; }  // no music here: the DJ spin sound instead
    return { key: hit.track.key, at: hit.offset, seed: hit.track.title || hit.track.key };
  };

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
      send('remove_track', [el.getAttribute('data-id')]).then(function (r) { if (r.ok) { B.sound.play('snip'); } });
    },
    move: function (el) { send('move_track', [el.getAttribute('data-id'), Number(el.getAttribute('data-to'))]); },
    burn: function () { send('start_burn', [false]); },
    burnWithout: function () { send('start_burn', [true]); },
    showProblems: function () { send('show_problems'); },
    retry: function (el) { send('retry_track', [el.getAttribute('data-id')]); },
    findAnother: function (el) { send('find_another', [el.getAttribute('data-id')]); },
    updateEngine: function () { send('update_engine'); },
    openDisc: function (el) {
      send('open_disc', [el.getAttribute('data-id')]).then(function (r) { if (r.ok) { ui.screen = 'burn'; render(); } });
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
      if (t) { B.listen.toggle(t.id, t.key, t.title, t.duration); }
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
      send('remove_library_disc', [el.getAttribute('data-id')]).then(function (r) { if (r.ok) { B.sound.play('snip'); } render(); });
    },
    continueBurn: function () { B.sound.play('thunk'); send('continue_burn'); },
    eraseBurn: function () { send('erase_and_burn'); },
    exportFolder: function () { send('export_folder'); },
    cancelAsk: function () { ui.confirmCancel = true; render(); },
    cancelNo: function () { ui.confirmCancel = false; render(); },
    cancelYes: function () { ui.confirmCancel = false; send('cancel_burn'); },
    retryBurn: function () { send('retry_burn', [ui.retrySpeed]); },
    backToTracks: function () { ui.screen = 'burn'; send('dismiss').then(render); },
    anotherCopy: function () { ui.screen = 'burn'; send('dismiss').then(render); },
    finish: function () { ui.screen = 'library'; send('new_disc').then(render); },
    newDisc: function () { B.listen.stop(); ui.screen = 'burn'; send('new_disc').then(render); },
    finishSetup: function () { ui.screen = 'library'; send('finish_setup').then(render); },
    setting: function (el) {
      var value = el.getAttribute('data-value');
      send('save_setting', [el.getAttribute('data-key'), el.getAttribute('data-type') === 'int' ? Number(value) : value]);
    },
    openFolder: function () { send('open_data_folder'); },
    clearCache: function () { B.listen.stop(); send('clear_cache'); },
    copyTracklist: function () {
      var text = tracklistText();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { toast('Tracklist copied.'); }, function () { toast('Couldn’t reach the clipboard.', 'error'); });
      } else {
        toast('Couldn’t reach the clipboard.', 'error');
      }
    },
    notYet: function () { toast('That one comes in a later step.'); }
  };

  var QUIET = { play: 1, rename: 1, remove: 1, continueBurn: 1, renameLibrary: 1, removeLibraryYes: 1 };  // these make their own sounds

  /* ---------- events ---------- */
  document.addEventListener('click', function (e) {
    var el = e.target.closest('[data-action]');
    if (!el || el.disabled || !state) { return; }
    var name = el.getAttribute('data-action');
    var fn = actions[name];
    if (!fn) { return; }
    e.preventDefault();
    if (!QUIET[name]) { B.sound.play(el.closest('.seg, .swatches') ? 'tick' : 'click'); }
    fn(el);
  });

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (form.getAttribute('data-form') !== 'addLink') { return; }
    e.preventDefault();
    var input = form.querySelector('input');
    var value = input.value.trim();
    send('add_link', [value], true).then(function (r) {
      if (r.ok) { input.value = ''; ui.addError = ''; B.sound.play('pop'); } else { ui.addError = r.message || ''; B.sound.play('error'); }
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
  });

  document.addEventListener('keydown', function (e) {
    var t = e.target, input = t.getAttribute ? t.getAttribute('data-input') : null;
    if (input === 'rename' && e.key === 'Enter') { t.blur(); }
    if (RENAMES[input]) {
      if (e.key === 'Enter') { e.preventDefault(); finishRename(t, true); }
      if (e.key === 'Escape') { e.preventDefault(); finishRename(t, false); }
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

  /* Drop a link from the browser onto the window. */
  document.addEventListener('dragover', function (e) {
    var types = e.dataTransfer ? Array.prototype.slice.call(e.dataTransfer.types) : [];
    if (types.indexOf('text/uri-list') >= 0 || types.indexOf('text/plain') >= 0) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; }
  });
  document.addEventListener('drop', function (e) {
    if (!e.dataTransfer) { return; }
    var text = e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain');
    if (text) {
      e.preventDefault();
      addLinks(text.split('\n').filter(function (line) { return line.charAt(0) !== '#'; }).join(' '));
    }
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
    document.addEventListener('visibilitychange', function () { send('window_visible', [!document.hidden], true); });
    return b.call('get_state');
  }).then(function (s) {
    if (!state) { receive(s); }
  }).catch(function (err) {
    root.innerHTML = '<div class="page"><p class="alert">BurnIT couldn’t start: ' + B.esc(err && err.message ? err.message : err) + '</p></div>';
  });
})(window.BurnIT);
