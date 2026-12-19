/* BurnIT's sound: button clicks, the laser, the finishing chime, a taste of each song while it
   burns, listening to a downloaded track, and scratching a disc by hand.

   Every effect is synthesised with the Web Audio API, so there are no sound files to license.
   Music comes from Python's local server (/media/<token>/...). In the browser preview there
   is no server, so made-up tunes stand in for the music. */
(function (B) {
  'use strict';

  var ctx = null, out = null, sfxBus = null, musicBus = null;
  var cfg = { sounds: true, spinSound: true, media: '' };
  var noiseCache = null, crackleCache = null;
  var unlocked = false;   // the person has touched the page, so sound is allowed
  var napTimer = null;
  var NAP_AFTER = 30000;  // ms of quiet before the sound device is let go (waking it takes ~0.1 s)

  function context() {
    if (ctx) { return ctx; }
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) { return null; }
    try { ctx = new AC({ latencyHint: 'interactive' }); } catch (e) { return null; }
    out = ctx.createDynamicsCompressor();  // keeps stacked sounds from ever clipping
    out.threshold.value = -8;
    out.ratio.value = 6;
    out.connect(ctx.destination);
    sfxBus = ctx.createGain();
    sfxBus.gain.value = 0.55;
    sfxBus.connect(out);
    musicBus = ctx.createGain();
    musicBus.gain.value = 0.9;
    musicBus.connect(out);
    return ctx;
  }

  /* Browsers only allow sound after the person has touched the page, so nothing is set up
     before then. */
  function unlock() {
    discMusic.lastInput = Date.now();
    if (discMusic.idle) { discMusic.idle = false; discUpdate(); }  // someone's back: the disc plays again
    if (discMusic.blocked) { discMusic.blocked = false; discUpdate(); }  // inside the click: now it may play
    if (unlocked) { return; }
    var c = context();
    if (!c) { return; }
    unlocked = true;
    if (c.state !== 'running') { c.resume().catch(function () {}); }
    napSoon();
    discUpdate();  // the disc on screen may start its music now
  }
  ['pointerdown', 'keydown'].forEach(function (type) { document.addEventListener(type, unlock, true); });

  /* While the sound runs, the computer's sound device stays open, and on a Mac that alone
     keeps the computer from going to sleep. So after a quiet spell the sound is paused, and
     the next sound wakes it. */
  function napSoon() {
    clearTimeout(napTimer);
    napTimer = setTimeout(nap, NAP_AFTER);
  }

  function nap() {
    napTimer = null;
    if (!ctx || ctx.state !== 'running') { return; }
    if (laser || preview.src || listening.src || scratch.active) { napSoon(); return; }
    if (scratch.node) { scratch.node.port.postMessage({ type: 'clear' }); scratch.win = null; }  // lets go of the scratch audio too
    ctx.suspend().catch(function () {});
  }

  /* The sound, ready to play, or null before the person has touched the page. Sounds can be
     scheduled straight away: if it was paused, they play as soon as it has woken. */
  function running() {
    if (!ctx || !unlocked) { return null; }
    if (ctx.state !== 'running') { ctx.resume().catch(function () {}); }
    napSoon();
    return ctx;
  }

  B.audio = {
    configure: function (next) {
      cfg.sounds = next.sounds !== false;
      cfg.spinSound = next.spinSound !== false;
      cfg.media = next.media || '';
    },
    url: function (kind, key, query) {
      return cfg.media ? cfg.media + '/' + kind + '/' + encodeURIComponent(key) + (query || '') : '';
    },
    /* A whole song for an <audio> element. Songs are kept in the format they came in, and the
       server makes a copy of any this window can't play; plain: a WAV copy, for one that failed. */
    track: function (key, plain) {
      return B.audio.url('track', key, '?can=' + (plain ? 'wav' : playable()));
    },
    hasServer: function () { return !!cfg.media; },
    /* A song's picture ('art', by its key) or a disc's own cover ('cover', by its id and which
       one it is). The browser preview makes its own (see mock.js). */
    picture: function (kind, key, version) {
      if (cfg.media) { return B.audio.url(kind, key, version ? '?v=' + encodeURIComponent(version) : ''); }
      return B.previewPicture ? B.previewPicture(kind, key, version) : '';
    }
  };

  var canPlay = null;
  function playable() {
    if (canPlay === null) {
      var el = document.createElement('audio'), types = {
        webm: 'audio/webm; codecs="opus"', m4a: 'audio/mp4; codecs="mp4a.40.2"', mp3: 'audio/mpeg', flac: 'audio/flac', wav: 'audio/wav'
      };
      canPlay = Object.keys(types).filter(function (ext) { return !!(el.canPlayType && el.canPlayType(types[ext])); }).join(',');
    }
    return canPlay;
  }

  /* ------------------------------------------------------------------ building blocks */

  function noise(seconds) {
    var c = context();
    if (noiseCache && noiseCache.duration >= seconds) { return noiseCache; }
    var len = Math.floor(c.sampleRate * seconds), buf = c.createBuffer(1, len, c.sampleRate), d = buf.getChannelData(0);
    for (var i = 0; i < len; i++) { d[i] = Math.random() * 2 - 1; }
    noiseCache = buf;
    return buf;
  }

  function env(param, t, peak, attack, decay, from) {
    param.cancelScheduledValues(t);
    param.setValueAtTime(from || 0.0001, t);
    param.exponentialRampToValueAtTime(Math.max(0.0002, peak), t + attack);
    param.exponentialRampToValueAtTime(0.0001, t + attack + decay);
  }

  function tone(type, freq, t, peak, attack, decay, bendTo, dest) {
    var c = context(), o = c.createOscillator(), g = c.createGain();
    o.type = type;
    o.frequency.setValueAtTime(freq, t);
    if (bendTo) { o.frequency.exponentialRampToValueAtTime(bendTo, t + attack + decay); }
    env(g.gain, t, peak, attack, decay);
    o.connect(g);
    g.connect(dest || sfxBus);
    o.start(t);
    o.stop(t + attack + decay + 0.05);
  }

  function burst(t, freq, q, peak, decay, dest) {
    var c = context(), src = c.createBufferSource(), f = c.createBiquadFilter(), g = c.createGain();
    src.buffer = noise(0.5);
    f.type = 'bandpass';
    f.frequency.value = freq;
    f.Q.value = q;
    env(g.gain, t, peak, 0.001, decay);
    src.connect(f);
    f.connect(g);
    g.connect(dest || sfxBus);
    src.start(t, Math.random() * 0.3);
    src.stop(t + decay + 0.05);
  }

  /* ------------------------------------------------------------------ sound effects */

  var effects = {
    // a solid, plasticky button click
    click: function (t) {
      burst(t, 3800, 1.4, 0.55, 0.018);
      tone('triangle', 1500, t, 0.32, 0.002, 0.045, 420);
    },
    // a lighter tick for switches and segment buttons
    tick: function (t) {
      burst(t, 5200, 2, 0.4, 0.012);
      tone('sine', 2100, t, 0.16, 0.001, 0.025, 1300);
    },
    // a track landing on the disc
    pop: function (t) {
      tone('sine', 280, t, 0.42, 0.004, 0.11, 920);
      tone('sine', 1400, t + 0.05, 0.12, 0.003, 0.08);
    },
    // taking a track off
    snip: function (t) {
      burst(t, 2600, 1.2, 0.4, 0.03);
      tone('triangle', 700, t, 0.22, 0.002, 0.07, 260);
    },
    // the tray closing
    thunk: function (t) {
      tone('sine', 95, t, 0.6, 0.004, 0.22, 55);
      burst(t, 420, 0.7, 0.5, 0.09);
      burst(t + 0.16, 1800, 2, 0.25, 0.03);
    },
    // something was refused
    error: function (t) {
      tone('square', 196, t, 0.12, 0.004, 0.09);
      tone('square', 147, t + 0.12, 0.12, 0.004, 0.14);
    },
    // a download finished
    ready: function (t) {
      tone('sine', 1046, t, 0.12, 0.003, 0.16);
      tone('sine', 1568, t + 0.07, 0.1, 0.003, 0.2);
    },
    // the disc is done: a bright little chime, then a shimmer
    ding: function (t) {
      [523.25, 659.25, 783.99, 1046.5].forEach(function (f, i) {
        bell(f, t + i * 0.11, 0.3 - i * 0.03, 1.8);
      });
      bell(2093, t + 0.5, 0.08, 2.4);
    }
  };

  function bell(freq, t, peak, decay) {
    var c = context(), car = c.createOscillator(), mod = c.createOscillator(), mg = c.createGain(), g = c.createGain();
    car.frequency.value = freq;
    mod.frequency.value = freq * 3.5;
    mg.gain.setValueAtTime(freq * 2.2, t);
    mg.gain.exponentialRampToValueAtTime(1, t + decay);
    mod.connect(mg);
    mg.connect(car.frequency);
    env(g.gain, t, peak, 0.004, decay);
    car.connect(g);
    g.connect(sfxBus);
    car.start(t);
    mod.start(t);
    car.stop(t + decay + 0.1);
    mod.stop(t + decay + 0.1);
  }

  B.sound = {
    play: function (name) {
      if (!cfg.sounds) { return; }
      var c = running();
      if (!c || !effects[name]) { return; }
      try { effects[name](c.currentTime + 0.005); } catch (e) { /* never let a sound break a click */ }
    }
  };

  /* ------------------------------------------------------------------ the laser

     A soft motor hum, the whirr of the disc, and a faint high laser tone. A CD spins
     slower as the laser moves outwards (the groove passes the laser at a constant speed),
     so the whirr drops as the burn goes on. */
  var laser = null;

  B.sound.laser = {
    start: function () {
      if (laser || !cfg.sounds) { return; }
      var c = running();
      if (!c) { return; }
      var t = c.currentTime;
      var master = c.createGain();
      master.gain.setValueAtTime(0.0001, t);
      master.gain.exponentialRampToValueAtTime(0.6, t + 0.8);
      master.connect(sfxBus);

      var hiss = c.createBufferSource(), band = c.createBiquadFilter(), hissGain = c.createGain();
      hiss.buffer = noise(2);
      hiss.loop = true;
      band.type = 'bandpass';
      band.frequency.value = 900;
      band.Q.value = 0.9;
      hissGain.gain.value = 0.09;
      hiss.connect(band); band.connect(hissGain); hissGain.connect(master);

      var wobble = c.createOscillator(), wobbleDepth = c.createGain();
      wobble.frequency.value = 8;  // the disc's spin, felt as a flutter
      wobbleDepth.gain.value = 0.035;
      wobble.connect(wobbleDepth); wobbleDepth.connect(hissGain.gain);

      var motor = c.createOscillator(), motorLow = c.createBiquadFilter(), motorGain = c.createGain();
      motor.type = 'sawtooth';
      motor.frequency.value = 62;
      motorLow.type = 'lowpass';
      motorLow.frequency.value = 260;
      motorGain.gain.value = 0.05;
      motor.connect(motorLow); motorLow.connect(motorGain); motorGain.connect(master);

      var beam = c.createOscillator(), beamGain = c.createGain(), shimmer = c.createOscillator(), shimmerDepth = c.createGain();
      beam.frequency.value = 2350;
      beamGain.gain.value = 0.012;
      shimmer.frequency.value = 5.5;
      shimmerDepth.gain.value = 14;
      shimmer.connect(shimmerDepth); shimmerDepth.connect(beam.frequency);
      beam.connect(beamGain); beamGain.connect(master);

      [hiss, wobble, motor, beam, shimmer].forEach(function (n) { n.start(t); });
      laser = { master: master, band: band, wobble: wobble, motor: motor, nodes: [hiss, wobble, motor, beam, shimmer] };
    },
    /* where: 0 at the centre of the disc, 1 at the edge */
    set: function (where) {
      var c = running();
      if (!laser || !c) { return; }
      var r = 0.38 + 0.58 * Math.max(0, Math.min(1, where));
      var spin = 0.38 / r;  // relative turning speed
      var t = c.currentTime;
      laser.wobble.frequency.setTargetAtTime(4 + 8 * spin, t, 0.4);
      laser.band.frequency.setTargetAtTime(600 + 700 * spin, t, 0.4);
      laser.motor.frequency.setTargetAtTime(48 + 22 * spin, t, 0.4);
    },
    stop: function () {
      var c = ctx;
      if (!laser || !c) { laser = null; return; }
      var t = c.currentTime, l = laser;
      laser = null;
      l.master.gain.cancelScheduledValues(t);
      l.master.gain.setValueAtTime(Math.max(0.0001, l.master.gain.value), t);
      l.master.gain.exponentialRampToValueAtTime(0.0001, t + 0.6);
      l.nodes.forEach(function (n) { try { n.stop(t + 0.7); } catch (e) { /* already stopped */ } });
    }
  };

  /* ------------------------------------------------------------------ made-up tunes (browser preview) */

  var tunes = {};
  function hash(text) {
    var h = 2166136261;
    text = String(text || '');
    for (var i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }

  B.tune = function (seed, seconds, offset) {
    var id = seed + '|' + seconds + '|' + (offset || 0);
    if (!tunes[id]) { tunes[id] = makeTune(seed, seconds, offset); }
    return tunes[id];
  };

  function makeTune(seed, seconds, offset) {
    var c = context();
    var rate = 22050, len = Math.floor(rate * seconds), buf = c.createBuffer(1, len, rate), d = buf.getChannelData(0);
    var h = hash(seed), base = 196 * Math.pow(2, (h % 7) / 12), tempo = 3 + (h >>> 3) % 3;
    var pattern = [[0, 4, 7, 12, 7, 4, 7, 11], [0, 3, 7, 10, 12, 10, 7, 3], [0, 7, 4, 12, 7, 16, 12, 7]][(h >>> 5) % 3];
    var roots = (h >>> 7) % 2 ? [0, 9, 5, 7] : [0, 5, 7, 5];
    var phase = 0, bassPhase = 0, start = offset || 0;
    for (var i = 0; i < len; i++) {
      var t = start + i / rate;
      var step = Math.floor(t * tempo), note = pattern[step % 8], root = roots[Math.floor(step / 8) % 4];
      var f = base * Math.pow(2, (note + root) / 12);
      phase += 2 * Math.PI * f / rate;
      bassPhase += 2 * Math.PI * (base / 2) * Math.pow(2, root / 12) / rate;
      var pluck = Math.exp(-9 * ((t * tempo) % 1) / tempo);
      var swell = Math.sin(Math.PI * ((t * tempo / 8) % 1));
      d[i] = 0.32 * pluck * Math.sin(phase) + 0.14 * swell * Math.sin(bassPhase);
    }
    return buf;
  }

  function fetchBuffer(url) {
    return fetch(url).then(function (r) {
      if (!r.ok) { throw new Error('audio ' + r.status); }
      return r.arrayBuffer();
    }).then(function (data) {
      return new Promise(function (resolve, reject) {
        // Promise form where there is one; older WebKit only has callbacks.
        var p = context().decodeAudioData(data, resolve, reject);
        if (p && p.then) { p.then(resolve, reject); }
      });
    });
  }

  /* ------------------------------------------------------------------ a taste of each song while it burns */

  var preview = { key: null, src: null, gain: null };

  B.preview = {
    play: function (key, seed) {
      var c = running();
      if (!c || !key || preview.key === key) { return; }
      B.preview.stop();
      preview.key = key;
      var load = B.audio.hasServer() ? fetchBuffer(B.audio.url('clip', key)) : Promise.resolve(B.tune(seed || key, 14, 40));
      load.then(function (buf) {
        if (preview.key !== key) { return; }
        var t = c.currentTime, src = c.createBufferSource(), g = c.createGain();
        src.buffer = buf;
        g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(0.7, t + 0.6);
        g.gain.setValueAtTime(0.7, t + Math.max(0.7, buf.duration - 1.2));
        g.gain.exponentialRampToValueAtTime(0.0001, t + buf.duration);
        src.connect(g);
        g.connect(musicBus);
        src.start(t);
        preview.src = src;
        preview.gain = g;
      }).catch(function () { /* no clip: the burn carries on quietly */ });
    },
    stop: function () {
      var c = ctx;
      if (preview.src && c) {
        var t = c.currentTime;
        preview.gain.gain.cancelScheduledValues(t);
        preview.gain.gain.setValueAtTime(Math.max(0.0001, preview.gain.gain.value), t);
        preview.gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.5);
        try { preview.src.stop(t + 0.55); } catch (e) { /* already ended */ }
      }
      preview.key = null;
      preview.src = preview.gain = null;
    }
  };

  /* ------------------------------------------------------------------ the disc on screen plays its music

     While the disc on the Burn or Done screen turns by itself, its songs play one after
     another, like a CD in a player. Grabbing it takes over (see scratching below); let go
     and it plays on from wherever the needle was left. The browser streams each song from
     the local server, so nothing big is held in memory, and the sound card isn't needed by
     the page's own sound for it. */
  var DISC_LEVEL = 0.45;
  // list: the songs it can play, in order [{key, length}]; key/index: the one playing;
  // on: playing; held: a hand is on the disc; last: {key, at} where it stopped; allowed: from app.js
  // blocked: not allowed to play until a click; failed: songs that wouldn't play (until the list
  // changes); idle: stopped after a long while with nobody at the computer, so it can sleep;
  // paused: paused from outside BurnIT (media keys), so it stays paused on this disc.
  // chosen: a song was picked to play (from the track list, or by clicking the disc), so the disc
  // plays even with its music switched off in Settings; stopped: paused from the track list, until
  // a song is picked again or the screen changes; quiet: a single song is playing over it (B.listen).
  // shown: the song onchange last said is playing.
  var discMusic = { el: null, list: [], key: null, index: 0, on: false, held: false, last: null, allowed: false,
    blocked: false, failed: {}, plain: {}, fade: null, startAt: 0, startedAt: 0, lastInput: Date.now(), idle: false,
    paused: false, listKey: '', chosen: false, stopped: false, quiet: false, shown: null, onchange: null };

  /* Tell the page which song is playing now, when that changes (not while a hand is on the disc). */
  function discChanged() {
    var now = discMusic.on ? discMusic.key : null;
    if (discMusic.held || now === discMusic.shown) { return; }
    discMusic.shown = now;
    if (discMusic.onchange) { discMusic.onchange(now); }
  }
  var IDLE_AFTER = 10 * 60 * 1000;  // ms with no input before the disc stops playing by itself

  function discEl() {
    if (discMusic.el) { return discMusic.el; }
    var el = new Audio();
    el.preload = 'auto';
    el.addEventListener('ended', function () { if (discMusic.on) { discNext(); } });  // (not one fading out)
    el.addEventListener('error', function () {
      if (!discMusic.on) { return; }
      var key = discMusic.key;
      if (!discMusic.plain[key]) {  // once more, as a plain WAV copy this window surely plays
        discMusic.plain[key] = true;
        // After the failed start has finished failing: a new start inside it would fail with it.
        setTimeout(function () { if (discMusic.on && discMusic.key === key) { discStart(discMusic.index, discMusic.startAt); } }, 0);
        return;
      }
      discMusic.failed[discMusic.key] = true;  // not tried again until the disc's songs change
      discNext();
    });
    el.addEventListener('pause', function () {
      // Paused from outside (media keys, the system): stay paused. Our own pauses set `on`
      // first; a new song's src fires a pause of its own as it starts, and so does a song ending.
      if (!discMusic.on || el.ended || Date.now() - discMusic.startedAt < 1000) { return; }
      discMusic.on = false;
      discMusic.paused = true;
      discMusic.last = { key: discMusic.key, at: el.currentTime || 0 };
      discChanged();
    });
    discMusic.el = el;
    return el;
  }

  function discFade(target, ms, then) {
    var el = discMusic.el;
    clearInterval(discMusic.fade);
    discMusic.fade = null;
    if (B.pageHidden() || ms <= 0) { el.volume = target; if (then) { then(); } return; }
    var from = el.volume, steps = Math.max(1, Math.round(ms / 30)), i = 0;
    discMusic.fade = setInterval(function () {
      i++;
      el.volume = Math.max(0, Math.min(1, from + (target - from) * i / steps));
      if (i >= steps) { clearInterval(discMusic.fade); discMusic.fade = null; if (then) { then(); } }
    }, 30);
  }

  function discIndexOf(key) {
    for (var i = 0; i < discMusic.list.length; i++) { if (discMusic.list[i].key === key) { return i; } }
    return -1;
  }

  function discStart(index, at) {
    var el = discEl(), song = discMusic.list[index];
    discMusic.index = index;
    discMusic.key = song.key;
    discMusic.on = true;
    discMusic.startAt = at || 0;
    discMusic.startedAt = Date.now();
    clearInterval(discMusic.fade);
    el.volume = 0;
    el.src = B.audio.track(song.key, discMusic.plain[song.key]) + (at > 0.5 ? '#t=' + at.toFixed(2) : '');
    var p = el.play();
    if (p && p.then) {
      p.then(function () { discMusic.blocked = false; if (discMusic.on) { discFade(DISC_LEVEL, 400); } }, function (e) {
        // Not allowed to start without a click: the next click starts it (see unlock).
        if (e && e.name === 'NotAllowedError') {
          discMusic.blocked = true;
          discMusic.on = false;
          discMusic.last = { key: song.key, at: at || 0 };
          discChanged();
        }
      });
    } else {
      discFade(DISC_LEVEL, 400);
    }
    discChanged();
  }

  /* The next song that will play, from index on (round again after the last), or -1. */
  function discPlayable(index) {
    var n = discMusic.list.length;
    for (var i = 0; i < n; i++) {
      var j = (index + i) % n;
      if (!discMusic.failed[discMusic.list[j].key]) { return j; }
    }
    return -1;
  }

  function discNext() {
    if (Date.now() - discMusic.lastInput > IDLE_AFTER) {  // nobody's there: let the computer sleep
      discMusic.idle = true;
      discPause(true);
      return;
    }
    var next = discMusic.list.length ? discPlayable(discMusic.index + 1) : -1;
    if (next < 0) { discPause(true); return; }  // none of them will play
    discStart(next, 0);
  }

  function discPause(now) {
    var el = discMusic.el;
    if (!el || !discMusic.on) { return; }
    discMusic.on = false;
    // Before the song has loaded its position reads 0: keep where it was asked to start.
    discMusic.last = { key: discMusic.key, at: el.readyState >= 1 ? (el.currentTime || 0) : discMusic.startAt };
    discFade(0, now ? 0 : 250, function () { if (!discMusic.on) { el.pause(); } });
    discChanged();
  }

  function discUpdate() {
    var d = discMusic;
    var hidden = B.pageHidden();
    var want = (d.allowed || d.chosen) && d.list.length > 0 && !d.held && !d.blocked && !d.idle && !d.paused &&
      !d.stopped && !d.quiet && unlocked && !hidden && B.audio.hasServer();
    if (!want) { discPause(hidden); return; }
    if (d.on) {
      var i = discIndexOf(d.key);
      if (i >= 0) { d.index = i; return; }  // carry on
      var after = discPlayable(Math.min(d.index, d.list.length - 1));  // its song was taken off: the next one
      if (after >= 0) { discStart(after, 0); } else { discPause(true); }
      return;
    }
    var from = d.last && discIndexOf(d.last.key) >= 0 && !d.failed[d.last.key] ? d.last : null;
    var first = from ? discIndexOf(from.key) : discPlayable(0);
    if (first >= 0) { discStart(first, from ? from.at : 0); }
  }

  B.discMusic = {
    /* list: the songs on the disc on screen that can be heard, in order ([{key, length}]), or
       none away from its screens. allowed: the disc may play by itself (the setting is on).
       quiet: a single song is playing (B.listen), so the disc doesn't. */
    update: function (list, allowed, quiet) {
      discMusic.list = list || [];
      discMusic.allowed = !!allowed;
      discMusic.quiet = !!quiet;
      if (!discMusic.list.length || quiet) { discMusic.chosen = discMusic.stopped = false; }  // left its screen
      var listKey = discMusic.list.map(function (s) { return s.key; }).join(' ');
      if (listKey !== discMusic.listKey) {  // another disc, or its songs changed: try them all again
        discMusic.listKey = listKey;
        discMusic.failed = {};
        discMusic.paused = false;
      }
      discUpdate();
    },
    /* a hand is on a disc */
    hold: function () {
      discMusic.held = true;
      discPause(false);
    },
    /* the hand let go: carry on from {key, at} if given. Waits a moment, so a redraw that is
       leaving the screen gets to say so first. */
    resume: function (from) {
      discMusic.held = false;
      // Only a song on this disc: a disc elsewhere (the shelf, say) never sets what plays here.
      if (from && from.key && discIndexOf(from.key) >= 0) { discMusic.last = { key: from.key, at: from.at }; }
      setTimeout(function () { discUpdate(); discChanged(); }, 0);
    },
    /* Play the disc from this song (at seconds in), and on through the ones after it, like a
       CD player. False if it isn't one of the disc's songs. */
    jump: function (key, at) {
      var d = discMusic, i = discIndexOf(key);
      if (i < 0) { return false; }
      d.chosen = true;
      d.paused = d.stopped = d.idle = false;
      delete d.failed[key];
      d.lastInput = Date.now();
      d.last = { key: key, at: at || 0 };
      if (d.on) { discStart(i, at || 0); } else { discUpdate(); }
      discChanged();
      return true;
    },
    /* Pause it from the track list: it stays paused until a song is picked again. */
    pause: function () {
      discMusic.chosen = false;
      discMusic.stopped = true;
      discPause(false);
      discChanged();
    },
    /* Where its music is: {key, at}, playing or where it last stopped, or null. */
    position: function () {
      var d = discMusic;
      if (d.on && d.el) { return { key: d.key, at: d.el.readyState >= 1 ? (d.el.currentTime || 0) : d.startAt }; }
      return d.last ? { key: d.last.key, at: d.last.at } : null;
    },
    onchange: function (fn) { discMusic.onchange = fn; }
  };

  /* ------------------------------------------------------------------ listening to a track */

  var listening = { id: null, el: null, src: null, gain: null, started: 0, duration: 0, onchange: null, ducked: false };
  var LISTEN_LEVEL = 0.8;

  function listenLevel() { return listening.ducked ? LISTEN_LEVEL * 0.25 : LISTEN_LEVEL; }

  /* Stop what's playing without telling anyone: toggle() says what plays next. */
  function listenHalt() {
    if (listening.el) { listening.el.pause(); listening.el.removeAttribute('src'); }
    if (listening.src) { try { listening.src.stop(); } catch (e) { /* ended */ } }
    var had = listening.id !== null;
    listening.id = listening.el = listening.src = listening.gain = null;
    return had;
  }

  function listenChanged() { if (listening.onchange) { listening.onchange(listening.id); } }

  B.listen = {
    onchange: function (fn) { listening.onchange = fn; },
    position: function () {
      if (listening.el) { return { at: listening.el.currentTime, of: listening.el.duration || listening.duration }; }
      if (listening.src && ctx) { return { at: ctx.currentTime - listening.started, of: listening.duration }; }
      return null;
    },
    toggle: function (id, key, seed, duration) {
      var same = listening.id === id;
      // Straight from one track to another: never a moment of "nothing playing", which would
      // start the disc's own music for an instant and lose its place.
      var had = listenHalt();
      if (same) { if (had) { listenChanged(); } return; }
      listening.id = id;
      listening.duration = duration || 0;
      if (B.audio.hasServer()) {
        var el = new Audio(B.audio.track(key)), retried = false;
        el.volume = listenLevel();
        el.addEventListener('ended', function () { if (listening.el === el) { B.listen.stop(); } });
        el.addEventListener('error', function () {
          if (listening.el !== el) { return; }
          if (retried) { B.listen.stop(); return; }
          retried = true;  // once more, as a plain WAV copy this window surely plays
          setTimeout(function () {  // (once the failed start has finished failing)
            if (listening.el !== el) { return; }
            el.src = B.audio.track(key, true);
            el.play().catch(function (e) { if (listening.el === el && e && e.name === 'NotAllowedError') { B.listen.stop(); } });
          }, 0);
        });
        listening.el = el;
        el.play().catch(function (e) {
          // A song that won't play in this format is retried (see 'error'); the retry ends this one.
          if (listening.el !== el || (e && (e.name === 'NotSupportedError' || e.name === 'AbortError'))) { return; }
          B.listen.stop();
        });
      } else {
        var c = running();
        if (!c) { listening.id = null; return; }
        var buf = B.tune(seed || key, 30, 0), src = c.createBufferSource(), g = c.createGain();
        src.buffer = buf;
        g.gain.value = listenLevel();
        listening.gain = g;
        src.connect(g);
        g.connect(musicBus);
        src.onended = function () { if (listening.src === src) { B.listen.stop(); } };
        src.start();
        listening.src = src;
        listening.started = c.currentTime;
        listening.duration = buf.duration;
      }
      listenChanged();
    },
    stop: function () {
      if (listenHalt()) { listenChanged(); }
    },
    /* quieter while a disc is being scratched over it */
    duck: function (on) {
      listening.ducked = !!on;
      if (listening.el) { listening.el.volume = listenLevel(); }
      if (listening.gain) { listening.gain.gain.value = listenLevel(); }
    }
  };

  /* ------------------------------------------------------------------ scratching a disc

     Turning a disc by hand plays its music at the speed you turn it: faster, slower,
     or backwards. One full turn is 1.8 seconds of music, the same as a 33 rpm record.
     A disc whose music isn't downloaded makes a DJ-booth spin sound instead.

     On a disc whose songs follow one another (the Burn screen's), the needle runs from song
     to song, and spinning faster than the music can play skims ahead through them, the way
     a CD player's fast-forward does: short bits of each place it passes. */

  // How loud a held disc plays. The songs during a burn use 0.7. The music, sped up or slowed
  // down, is what you want to hear: the spin sound sits well under it, as noise sounds louder
  // than music at the same level.
  var SCRATCH_MUSIC_LEVEL = 0.8;
  var SPIN_NOISE_LEVEL = 0.15;

  // Music comes in stretches: a little behind the needle, for turning backwards, and more
  // ahead. As the needle nears either end of a stretch the next is fetched, so a long spin
  // either way never runs out. A stretch is mono at 22 kHz: about 2.6 MB once decoded.
  var BEHIND = 10, AHEAD = 20;

  // Music plays at up to 4 times its speed. Up to a turn a second (1.8 s of music a second)
  // the needle moves exactly as fast as the hand: scratching. Spun faster than that, and kept
  // spinning (a quick back-and-forth scratch doesn't count), it skims ahead faster and faster:
  // about 2 turns a second covers a 3-minute song in 10 seconds, 3 turns a second in 2.
  var PLAY_MAX = 4, SKIM_FROM = 1.8, SKIM_MAX = 240;  // seconds of music a second
  function skimSpeed(speed) {
    return speed <= SKIM_FROM ? speed : Math.min(SKIM_MAX, speed + 10 * (speed - SKIM_FROM) * (speed - SKIM_FROM));
  }

  // win: the stretch the player holds, {key, source, start, end (seconds into the track),
  // asked (where the last stretch fetched starts), last (it reaches the end of the track),
  // loading, stuck}
  // pressed: {key, at} where the disc was grabbed; needle: {key, at} where the music last was.
  // loads: how many stretches have been sent; loadId: the one the player should be playing
  // (reports about any other are old news, from a disc let go of a moment ago).
  // line: the songs of a disc whose music runs on from one to the next, {tracks: [{key, id, title,
  // start, end, length, seed, heard}] (start and end: seconds into the disc), t: where the needle
  // is on the disc, loading, jumped (when the player was last moved to catch up), spin: how fast
  // the disc has been turning lately (seconds of music a second), moved: when it last turned}.
  // pos: where the player is in its song, as it last said. noise: the spin sound is on.
  // loud: 1 while held, then how loud a let-go disc still is as it coasts (see coast).
  var scratch = { node: null, ready: null, token: 0, active: false, level: 0, win: null, pressed: null, needle: null,
    loads: 0, loadId: -1, line: null, pos: null, noise: false, loud: 1 };

  function spinNoise() { return cfg.sounds && cfg.spinSound; }

  function crackle() {
    if (crackleCache) { return crackleCache; }
    var c = context(), rate = c.sampleRate, len = Math.floor(rate * 1.6), buf = c.createBuffer(2, len, rate);
    for (var ch = 0; ch < 2; ch++) {
      var d = buf.getChannelData(ch), low = 0, band = 0;
      for (var i = 0; i < len; i++) {
        var white = Math.random() * 2 - 1;
        low += (white - low) * 0.06;            // the rumble of vinyl under the needle
        band += (white - band) * 0.5;
        var groove = Math.sin(2 * Math.PI * i / (rate * 0.2)) * 0.25 + 0.75;  // grooves passing
        var pop = Math.random() < 0.0003 ? (Math.random() * 2 - 1) * 0.3 : 0;  // dust
        d[i] = (low * 2.2 + (band - low) * 0.5) * groove * 0.7 + pop;
      }
    }
    crackleCache = buf;
    return buf;
  }

  /* Snippets are decoded at their own 22 kHz rather than the sound card's 48, which halves
     the memory a stretch takes. */
  var decoder = null;
  function decodeSmall(data) {
    if (!decoder) {
      var OAC = window.OfflineAudioContext || window.webkitOfflineAudioContext;
      try { decoder = new OAC(1, 1, 22050); } catch (e) { decoder = context(); }
    }
    return new Promise(function (resolve, reject) {
      var p = decoder.decodeAudioData(data, resolve, reject);
      if (p && p.then) { p.then(resolve, reject); }
    });
  }

  /* A stretch of music from `from` seconds in: {buf, start}. The server may start it earlier
     than asked (never past a song's end), and says where. */
  function stretch(source, from) {
    var seconds = BEHIND + AHEAD;
    if (source.tune || !B.audio.hasServer()) {
      return Promise.resolve({ buf: makeTune(source.seed || source.key, seconds, from), start: from });
    }
    var start = from;
    return fetch(B.audio.url('snippet', source.key, '?at=' + from.toFixed(2) + '&len=' + seconds)).then(function (r) {
      if (!r.ok) { throw new Error('audio ' + r.status); }
      var said = parseFloat(r.headers.get('X-Start'));
      if (isFinite(said) && said >= 0) { start = said; }
      return r.arrayBuffer();
    }).then(decodeSmall).then(function (buf) { return { buf: buf, start: start }; });
  }

  function hear(msg) {
    if (msg.id !== scratch.loadId) { return; }  // about a stretch since replaced
    var w = scratch.win;
    if (msg.type === 'held' && w && msg.key === w.key) {
      w.start = msg.start;
      w.end = msg.end;
    } else if (msg.type === 'at') {
      scratch.pos = msg.value;
      if (w && scratch.active) { scratch.needle = { key: w.key, at: msg.value }; }
      follow(msg.value);
    }
  }

  /* ---- a disc whose songs run on from one to the next ---- */

  /* The song at t seconds into the disc, and how far into it. In the gap after a song: its end. */
  function lineAt(line, t) {
    var ts = line.tracks, x = null, i;
    for (i = 0; i < ts.length && ts[i].start <= t; i++) { x = ts[i]; }
    if (!x) { return { x: ts[0], i: 0, offset: 0, gap: false }; }
    i--;
    var into = t - x.start, end = Math.max(0, x.length - 0.5);
    return { x: x, i: i, offset: Math.min(into, end), gap: into > end };
  }

  /* Tell the page where the needle is, once a frame at most (see app.js). */
  var needleFrame = null, needleShown = null;
  function needle(info) {
    needleShown = info;
    if (needleFrame !== null) { return; }
    needleFrame = requestAnimationFrame(function () {
      needleFrame = null;
      window.dispatchEvent(new CustomEvent('burnit:needle', { detail: needleShown }));
    });
  }

  /* Keep the player with the needle: the same song, near the same place. */
  function sync() {
    var line = scratch.line;
    if (!line || !scratch.active) { return; }
    var here = lineAt(line, line.t);
    needle({ t: line.t, id: here.x.id, number: here.i + 1, count: line.tracks.length, title: here.x.title,
      offset: here.offset, length: here.x.length });
    var node = scratch.node;
    if (!node || line.loading) { return; }  // not ready yet, or a stretch is on its way: it catches up after
    if (!here.x.heard) {  // a song that isn't downloaded yet: the spin sound while the needle's over it
      if (scratch.win || (!scratch.noise && scratch.level > 0)) {
        if (spinNoise()) { playNoise(node); } else {
          scratch.win = null;
          scratch.level = 0;
          node.port.postMessage({ type: 'gain', value: 0 });
        }
      }
      return;
    }
    var w = scratch.win, now = performance.now();
    if (w && w.key === here.x.key) {
      if (scratch.pos === null || Math.abs(scratch.pos - here.offset) < 1.5) { return; }  // keeping up
      if (now - line.jumped < 130) { return; }  // skimming: let each bit be heard for a moment
      if (here.offset >= w.start + 0.5 && here.offset <= w.end - 1) {
        node.port.postMessage({ type: 'seek', pos: here.offset });
        scratch.pos = here.offset;
        line.jumped = now;
        return;
      }
    }
    lineLoad(line, here.x, here.offset);
  }

  function lineLoad(line, x, at) {
    var token = scratch.token, node = scratch.node;
    var source = { key: x.key, at: at, seed: x.seed, length: x.length, tune: !!x.tune };
    line.loading = true;
    stretch(source, Math.max(0, at - BEHIND)).then(function (got) {
      line.loading = false;
      if (token !== scratch.token || scratch.line !== line) { return; }
      // The needle may have moved on while this came: where it is now, if it's still in here.
      var now = lineAt(line, line.t), pos = now.x.key === x.key ? now.offset : at;
      var end = got.start + got.buf.duration;
      if ((pos < got.start || pos > end - 0.5) && Math.abs(pos - at) > 1) { sync(); return; }  // already past: again
      pos = Math.max(got.start, Math.min(Math.max(got.start, end - 0.5), pos));  // (a song shorter than it said)
      scratch.win = { key: x.key, source: source, start: got.start, end: end, asked: got.start,
        last: got.buf.duration < BEHIND + AHEAD - 0.5, loading: false, stuck: false };
      scratch.noise = false;
      scratch.pos = pos;
      line.jumped = performance.now();
      send(node, got.buf, { type: 'load', key: x.key, start: got.start, pos: pos });
      scratch.level = SCRATCH_MUSIC_LEVEL;
      sendLevel(node);
      sync();
    }, function () {
      line.loading = false;
      x.heard = false;  // won't load: treated as not downloaded until the disc is grabbed again
      if (token === scratch.token && scratch.line === line) { sync(); }
    });
  }

  /* The needle is near the end of what's loaded: fetch the stretch around it. */
  function follow(at) {
    var w = scratch.win;
    if (!w || w.loading || w.stuck || !scratch.active || !scratch.node) { return; }
    var length = w.source.length || Infinity;
    var nearEnd = !w.last && at > w.end - 6 && w.end < length - 0.5;
    var nearStart = w.start > 0 && at < w.start + 4;
    var from = Math.max(0, at - BEHIND);
    // Only a stretch that adds something, and never the same one twice running.
    if ((!nearEnd && !nearStart) || Math.abs(from - w.start) < 1 || Math.abs(from - w.asked) < 1) { return; }
    w.asked = from;
    w.loading = true;
    stretch(w.source, from).then(function (got) {
      w.loading = false;
      if (scratch.win !== w || !scratch.node) { return; }
      w.last = got.buf.duration < BEHIND + AHEAD - 0.5;
      send(scratch.node, got.buf, { type: 'swap', key: w.key, start: got.start });
    }, function () { w.loading = false; w.stuck = true; });
  }

  function ensureNode() {
    var c = running();
    if (!c) { return Promise.reject(new Error('no audio yet')); }
    if (scratch.ready) { return scratch.ready; }
    if (c.audioWorklet && window.AudioWorkletNode) {
      scratch.ready = c.audioWorklet.addModule('js/scratch-worklet.js').then(function () {
        var node = new AudioWorkletNode(c, 'burnit-scratch', { numberOfInputs: 0, outputChannelCount: [2] });
        node.port.onmessage = function (e) { hear(e.data); };
        node.connect(musicBus);
        scratch.node = node;
        return node;
      }).catch(function () { return makeFallback(c); });
    } else {
      scratch.ready = Promise.resolve(makeFallback(c));
    }
    return scratch.ready;
  }

  /* Older web views without AudioWorklet: the same player as scratch-worklet.js, on the
     page's own thread. Keep the two in step. */
  function makeFallback(c) {
    var s = { ch: null, len: 0, srcRate: c.sampleRate, start: 0, key: null, id: 0, pos: 0, rate: 0, target: 0, gain: 0,
      gainTarget: 0, loop: false, noise: false, tick: 0 };
    function at() { return s.start + s.pos / s.srcRate; }
    function report(held) {
      var msgs = held ? [{ type: 'held', id: s.id, key: s.key, start: s.start, end: s.start + s.len / s.srcRate }] : [];
      msgs.push({ type: 'at', id: s.id, value: at() });
      setTimeout(function () { msgs.forEach(hear); }, 0);
    }
    var proc = c.createScriptProcessor(1024, 0, 2);
    proc.onaudioprocess = function (e) {
      var L = e.outputBuffer.getChannelData(0), R = e.outputBuffer.getChannelData(1), n = L.length;
      if (!s.ch) { L.fill(0); R.fill(0); return; }
      var step = s.srcRate / c.sampleRate, A = s.ch[0], Bc = s.ch[1] || A;
      for (var i = 0; i < n; i++) {
        s.rate += (s.target - s.rate) * 0.003;
        s.gain += (s.gainTarget - s.gain) * 0.002;
        var a = Math.abs(s.rate);
        var g = s.gain * (s.noise ? Math.min(1, a * 0.8) / (1 + 0.3 * Math.max(0, a - 1)) : Math.min(1, a * 3) / (1 + 0.1 * Math.max(0, a - 1)));
        var i0 = Math.floor(s.pos), f = s.pos - i0, i1 = i0 + 1;
        if (s.loop) { i0 = ((i0 % s.len) + s.len) % s.len; i1 = (i0 + 1) % s.len; }
        var ok = i0 >= 0 && i1 < s.len;
        L[i] = ok ? (A[i0] + (A[i1] - A[i0]) * f) * g : 0;
        R[i] = ok ? (Bc[i0] + (Bc[i1] - Bc[i0]) * f) * g : 0;
        s.pos += s.rate * step;
        if (!s.loop) { s.pos = Math.max(0, Math.min(s.len - 2, s.pos)); }
      }
      if (!s.loop && (s.gain > 0.001 || s.gainTarget > 0) && ++s.tick * n >= c.sampleRate * 0.1) { s.tick = 0; report(false); }
    };
    proc.connect(musicBus);
    var node = {
      port: {
        postMessage: function (m) {
          if (m.type === 'load' || m.type === 'swap') {
            var len = m.channels[0].length, pos;
            if (m.type === 'swap') {
              if (!s.ch || s.loop || m.key !== s.key) { return; }
              pos = (at() - m.start) * m.rate;
              if (pos < 0 || pos > len - 2) { return; }
            } else {
              pos = Math.max(0, Math.min(len - 2, ((m.pos || 0) - (m.start || 0)) * m.rate));
              s.loop = !!m.loop; s.noise = !!m.noise; s.key = m.key || null; s.id = m.id || 0;
            }
            s.ch = m.channels; s.len = len; s.srcRate = m.rate; s.start = m.start || 0; s.pos = pos;
            if (!s.loop) { report(true); }
          } else if (m.type === 'seek') {
            if (!s.ch || s.loop) { return; }
            s.pos = Math.max(0, Math.min(s.len - 2, (m.pos - s.start) * s.srcRate));
            report(false);
          } else if (m.type === 'rate') { s.target = m.value; }
          else if (m.type === 'gain') { s.gainTarget = m.value; }
          else if (m.type === 'clear') { s.ch = null; s.key = null; }
        }
      }
    };
    scratch.node = node;
    return node;
  }

  function send(node, buf, msg) {
    if (msg.type === 'load') { msg.id = scratch.loadId = ++scratch.loads; }
    var channels = [];
    for (var i = 0; i < Math.min(2, buf.numberOfChannels); i++) { channels.push(new Float32Array(buf.getChannelData(i))); }
    msg.channels = channels;
    msg.rate = buf.sampleRate;
    node.port.postMessage(msg, channels.map(function (a) { return a.buffer; }));
  }

  /* The held disc's level, as loud as a coasting disc still is: a sound that loads while it
     slows (the next song, or the spin sound) comes in at that, not at full level. */
  function sendLevel(node) {
    node.port.postMessage({ type: 'gain', value: scratch.level * scratch.loud });
  }

  function playNoise(node) {
    scratch.win = null;
    scratch.noise = true;
    send(node, crackle(), { type: 'load', start: 0, pos: 0, loop: true, noise: true });
    scratch.level = SPIN_NOISE_LEVEL;
    sendLevel(node);
  }

  B.scratch = {
    /* source: {key, at, seed, length, tune} for music, or null for the spin sound. A disc whose
       songs run on from one to the next also gives line: {tracks, t} (see scratch.line), and
       key is null where there's no music to hear where it was pressed. */
    grab: function (source) {
      var token = ++scratch.token;
      scratch.active = true;
      scratch.level = 0;  // silent until the sound has loaded
      scratch.loud = 1;  // held: full level (see coast)
      scratch.line = source && source.line ? { tracks: source.line.tracks, t: source.line.t, loading: false, jumped: 0,
        spin: 0, moved: 0 } : null;
      scratch.pos = null;
      scratch.noise = false;
      if (source && !source.key) { source = null; }
      scratch.pressed = source ? { key: source.key, at: Math.max(0, source.at || 0) } : null;
      scratch.needle = null;
      if (scratch.line) { sync(); }  // shows where the needle is
      B.discMusic.hold();  // your hand takes over from the disc's own music
      B.listen.duck(true);  // and a song you're listening to goes quiet under it
      if (!source && !spinNoise()) {  // the spin sound is switched off
        if (scratch.node) { scratch.node.port.postMessage({ type: 'gain', value: 0 }); }
        if (!scratch.line) { return Promise.resolve(); }
        // Quiet here, but the needle can still be turned to music further along.
        return ensureNode().then(function () { if (token === scratch.token) { sync(); } }).catch(function () {});
      }
      return ensureNode().then(function (node) {
        if (token !== scratch.token) { return; }
        node.port.postMessage({ type: 'rate', value: 0 });
        node.port.postMessage({ type: 'gain', value: 0 });
        if (!source) { playNoise(node); sync(); return; }
        var at = Math.max(0, source.at || 0), w = scratch.win;
        if (w && w.key === source.key && at >= w.start + 2 && at <= w.end - 4 && !scratch.noise) {
          node.port.postMessage({ type: 'seek', pos: at });  // that music is here already: no wait
          w.source = source;
          w.stuck = false;  // a fetch that failed last time may work now
          w.asked = -1e9;
          scratch.pos = at;
          scratch.level = SCRATCH_MUSIC_LEVEL;
          sendLevel(node);
          sync();
          return;
        }
        if (scratch.line) { scratch.line.loading = true; }  // this is the stretch the needle waits for
        var from = Math.max(0, at - BEHIND);
        scratch.win = null;  // what the player holds now is the last disc's, and so is anything it says
        scratch.loadId = -1;
        return stretch(source, from).then(function (got) {
          if (scratch.line) { scratch.line.loading = false; }
          if (token !== scratch.token) { return; }
          var buf = got.buf;
          scratch.win = { key: source.key, source: source, start: got.start, end: got.start + buf.duration, asked: got.start,
            last: buf.duration < BEHIND + AHEAD - 0.5, loading: false, stuck: false };
          scratch.pos = at;
          send(node, buf, { type: 'load', key: source.key, start: got.start, pos: at });
          scratch.level = SCRATCH_MUSIC_LEVEL;
          sendLevel(node);
          sync();  // the needle may have moved on while it loaded
        }, function () {
          if (scratch.line) { scratch.line.loading = false; }
          if (token !== scratch.token || !spinNoise()) { return; }
          playNoise(node);  // music didn't load: spin sound instead
        });
      }).catch(function () { /* no sound yet: the disc still spins */ });
    },
    /* rate: 1 = normal speed, -1 = backwards, 0 = held still */
    rate: function (value) {
      if (scratch.node && scratch.active) { scratch.node.port.postMessage({ type: 'rate', value: Math.max(-PLAY_MAX, Math.min(PLAY_MAX, value)) }); }
    },
    /* The disc turned by `seconds` of music, at `speed` seconds a second: on a disc whose songs
       run on, the needle moves along them (skimming when it's quicker than the music plays). */
    travel: function (seconds, speed) {
      var line = scratch.line;
      if (!line || !scratch.active || !seconds) { return; }
      var ts = line.tracks, last = ts[ts.length - 1], now = performance.now();
      // Kept spinning one way for a while (a quarter of a second or so), not a flick.
      var dt = line.moved ? Math.min(0.2, (now - line.moved) / 1000) : 0;
      line.moved = now;
      line.spin += (speed - line.spin) * (1 - Math.exp(-dt / 0.25));
      var steady = Math.abs(line.spin), boost = 1;
      if (steady > SKIM_FROM && (line.spin > 0) === (seconds > 0)) { boost = skimSpeed(steady) / steady; }
      line.t = Math.max(ts[0].start, Math.min(last.start + last.length, line.t + seconds * boost));
      sync();
    },
    release: function () {
      scratch.active = false;
      scratch.token++;
      if (scratch.node) {
        scratch.node.port.postMessage({ type: 'gain', value: 0 });
        scratch.node.port.postMessage({ type: 'rate', value: 0 });
      }
      // The disc plays on from wherever the needle was left (or where it was pressed).
      var p = scratch.pressed, n = scratch.needle;
      var from = n && p && n.key === p.key ? n : p;
      var line = scratch.line;
      if (line) {  // the needle on the disc, wherever it went: in the gap after a song, the next one
        var here = lineAt(line, line.t), ts = line.tracks;
        var i = here.gap && here.i + 1 < ts.length ? here.i + 1 : here.i, at = i === here.i ? here.offset : 0;
        while (i < ts.length && !ts[i].heard) { i++; at = 0; }  // one not downloaded yet: the next that is
        if (i < ts.length) { from = { key: ts[i].key, at: at }; }
        needle(null);
      }
      scratch.line = null;
      scratch.pressed = scratch.needle = null;
      B.listen.duck(false);
      B.discMusic.resume(from);
    },
    /* while a let-go disc is still coasting, its sound follows it, never louder than when held */
    coast: function (value, loudness) {
      if (!scratch.node || !scratch.active) { return; }
      scratch.node.port.postMessage({ type: 'rate', value: Math.max(-PLAY_MAX, Math.min(PLAY_MAX, value)) });
      scratch.loud = Math.max(0, Math.min(1, loudness));
      sendLevel(scratch.node);
    },
    /* for the tests: whether a disc's sound is on */
    busy: function () { return scratch.active; }
  };
})(window.BurnIT);
