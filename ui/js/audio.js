/* BurnIT's sound: button clicks, the laser, the finishing chime, a taste of each song while it
   burns, listening to a downloaded track, and scratching a disc by hand.

   Every effect is synthesised with the Web Audio API, so there are no sound files to license.
   Music comes from Python's local server (/media/<token>/...). In the browser preview there
   is no server, so made-up tunes stand in for the music. */
(function (B) {
  'use strict';

  var ctx = null, out = null, sfxBus = null, musicBus = null;
  var cfg = { sounds: true, media: '' };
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
    if (unlocked) { return; }
    var c = context();
    if (!c) { return; }
    unlocked = true;
    if (c.state !== 'running') { c.resume().catch(function () {}); }
    napSoon();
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
    if (scratch.node) { scratch.node.port.postMessage({ type: 'clear' }); }  // lets go of the scratch audio too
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
      cfg.media = next.media || '';
    },
    url: function (kind, key, query) {
      return cfg.media ? cfg.media + '/' + kind + '/' + encodeURIComponent(key) + (query || '') : '';
    },
    hasServer: function () { return !!cfg.media; }
  };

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
    },
    active: function () { return !!laser; }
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
    var c = context();
    var id = seed + '|' + seconds + '|' + (offset || 0);
    if (tunes[id]) { return tunes[id]; }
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
    tunes[id] = buf;
    return buf;
  };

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

  /* ------------------------------------------------------------------ listening to a track */

  var listening = { id: null, el: null, src: null, started: 0, duration: 0, onchange: null };

  function listenChanged() { if (listening.onchange) { listening.onchange(listening.id); } }

  B.listen = {
    onchange: function (fn) { listening.onchange = fn; },
    playing: function () { return listening.id; },
    position: function () {
      if (listening.el) { return { at: listening.el.currentTime, of: listening.el.duration || listening.duration }; }
      if (listening.src && ctx) { return { at: ctx.currentTime - listening.started, of: listening.duration }; }
      return null;
    },
    toggle: function (id, key, seed, duration) {
      var same = listening.id === id;
      B.listen.stop();
      if (same) { return; }
      listening.id = id;
      listening.duration = duration || 0;
      if (B.audio.hasServer()) {
        var el = new Audio(B.audio.url('track', key));
        el.addEventListener('ended', function () { if (listening.el === el) { B.listen.stop(); } });
        el.addEventListener('error', function () { if (listening.el === el) { B.listen.stop(); } });
        listening.el = el;
        el.play().catch(function () { if (listening.el === el) { B.listen.stop(); } });
      } else {
        var c = running();
        if (!c) { listening.id = null; return; }
        var buf = B.tune(seed || key, 30, 0), src = c.createBufferSource(), g = c.createGain();
        src.buffer = buf;
        g.gain.value = 0.8;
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
      if (listening.el) { listening.el.pause(); listening.el.removeAttribute('src'); }
      if (listening.src) { try { listening.src.stop(); } catch (e) { /* ended */ } }
      var had = listening.id !== null;
      listening.id = listening.el = listening.src = null;
      if (had) { listenChanged(); }
    }
  };

  /* ------------------------------------------------------------------ scratching a disc

     Turning a disc by hand plays its music at the speed you turn it: faster, slower,
     or backwards. One full turn is 1.8 seconds of music, the same as a 33 rpm record.
     A disc whose music isn't downloaded makes a DJ-booth spin sound instead. */

  // How loud a held disc plays. The songs during a burn use 0.7. Noise sounds louder than
  // music at the same level, so the spin sound sits lower.
  var SCRATCH_MUSIC_LEVEL = 0.5;
  var SPIN_NOISE_LEVEL = 0.25;

  var scratch = { node: null, ready: null, fallback: null, token: 0, active: false, level: 0 };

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

  function ensureNode() {
    var c = running();
    if (!c) { return Promise.reject(new Error('no audio yet')); }
    if (scratch.ready) { return scratch.ready; }
    if (c.audioWorklet && window.AudioWorkletNode) {
      scratch.ready = c.audioWorklet.addModule('js/scratch-worklet.js').then(function () {
        scratch.node = new AudioWorkletNode(c, 'burnit-scratch', { numberOfInputs: 0, outputChannelCount: [2] });
        scratch.node.connect(musicBus);
        return scratch.node;
      }).catch(function () { return makeFallback(c); });
    } else {
      scratch.ready = Promise.resolve(makeFallback(c));
    }
    return scratch.ready;
  }

  /* Older web views without AudioWorklet: the same playback, on the page's own thread. */
  function makeFallback(c) {
    var s = { ch: null, len: 0, srcRate: c.sampleRate, pos: 0, rate: 0, target: 0, gain: 0, gainTarget: 0, loop: false, noise: false };
    var proc = c.createScriptProcessor(1024, 0, 2);
    proc.onaudioprocess = function (e) {
      var L = e.outputBuffer.getChannelData(0), R = e.outputBuffer.getChannelData(1), n = L.length;
      if (!s.ch) { L.fill(0); R.fill(0); return; }
      var step = s.srcRate / c.sampleRate, A = s.ch[0], Bc = s.ch[1] || A;
      for (var i = 0; i < n; i++) {
        s.rate += (s.target - s.rate) * 0.003;
        s.gain += (s.gainTarget - s.gain) * 0.002;
        // Keep this level the same as in scratch-worklet.js.
        var a = Math.abs(s.rate);
        var g = s.gain * Math.min(1, a * (s.noise ? 0.8 : 1.6)) / (1 + 0.3 * Math.max(0, a - 1));
        var i0 = Math.floor(s.pos), f = s.pos - i0, i1 = i0 + 1;
        if (s.loop) { i0 = ((i0 % s.len) + s.len) % s.len; i1 = (i0 + 1) % s.len; }
        var ok = i0 >= 0 && i1 < s.len;
        L[i] = ok ? (A[i0] + (A[i1] - A[i0]) * f) * g : 0;
        R[i] = ok ? (Bc[i0] + (Bc[i1] - Bc[i0]) * f) * g : 0;
        s.pos += s.rate * step;
        if (!s.loop) { s.pos = Math.max(0, Math.min(s.len - 2, s.pos)); }
      }
    };
    proc.connect(musicBus);
    var node = {
      port: {
        postMessage: function (m) {
          if (m.type === 'load') {
            s.ch = m.channels; s.len = m.channels[0].length; s.srcRate = m.rate;
            s.pos = Math.max(0, Math.min(s.len - 2, m.pos * m.rate)); s.loop = !!m.loop; s.noise = !!m.noise;
          } else if (m.type === 'rate') { s.target = m.value; }
          else if (m.type === 'gain') { s.gainTarget = m.value; }
          else if (m.type === 'clear') { s.ch = null; }
        }
      }
    };
    scratch.node = node;
    return node;
  }

  function load(node, buf, pos, loop, isNoise) {
    var channels = [];
    for (var i = 0; i < Math.min(2, buf.numberOfChannels); i++) { channels.push(new Float32Array(buf.getChannelData(i))); }
    node.port.postMessage({ type: 'load', channels: channels, rate: buf.sampleRate, pos: pos, loop: loop, noise: isNoise },
      channels.map(function (a) { return a.buffer; }));
  }

  B.scratch = {
    /* source: {key, at, seed} for music, or null for the spin sound */
    grab: function (source) {
      var token = ++scratch.token;
      scratch.active = true;
      scratch.level = 0;  // silent until the sound has loaded
      if (!source && !cfg.sounds) {  // Sound effects are off: no spin sound
        if (scratch.node) { scratch.node.port.postMessage({ type: 'gain', value: 0 }); }
        return Promise.resolve();
      }
      return ensureNode().then(function (node) {
        if (token !== scratch.token) { return; }
        node.port.postMessage({ type: 'rate', value: 0 });
        node.port.postMessage({ type: 'gain', value: 0 });
        var lead = source ? Math.min(source.at || 0, 1.5) : 0;  // a little before the needle, for backwards
        var buffer;
        if (!source) {
          buffer = Promise.resolve(crackle());
        } else if (B.audio.hasServer()) {
          buffer = fetchBuffer(B.audio.url('snippet', source.key, '?at=' + Math.max(0, (source.at || 0) - lead).toFixed(2) + '&len=30'));
        } else {
          buffer = Promise.resolve(B.tune(source.seed || source.key, 30, Math.max(0, (source.at || 0) - lead)));
        }
        return buffer.then(function (buf) {
          if (token !== scratch.token) { return; }
          load(node, buf, source ? lead : 0, !source, !source);
          scratch.level = source ? SCRATCH_MUSIC_LEVEL : SPIN_NOISE_LEVEL;
          node.port.postMessage({ type: 'gain', value: scratch.level });
        }, function () {
          if (token !== scratch.token || !cfg.sounds) { return; }
          load(node, crackle(), 0, true, true);  // music didn't load: spin sound instead
          scratch.level = SPIN_NOISE_LEVEL;
          node.port.postMessage({ type: 'gain', value: scratch.level });
        });
      }).catch(function () { /* no sound yet: the disc still spins */ });
    },
    /* rate: 1 = normal speed, -1 = backwards, 0 = held still */
    rate: function (value) {
      if (scratch.node && scratch.active) { scratch.node.port.postMessage({ type: 'rate', value: Math.max(-4, Math.min(4, value)) }); }
    },
    release: function () {
      scratch.active = false;
      scratch.token++;
      if (scratch.node) {
        scratch.node.port.postMessage({ type: 'gain', value: 0 });
        scratch.node.port.postMessage({ type: 'rate', value: 0 });
      }
    },
    /* while a let-go disc is still coasting, its sound follows it, never louder than when held */
    coast: function (value, loudness) {
      if (!scratch.node) { return; }
      scratch.node.port.postMessage({ type: 'rate', value: Math.max(-4, Math.min(4, value)) });
      scratch.node.port.postMessage({ type: 'gain', value: Math.max(0, Math.min(1, loudness)) * scratch.level });
    }
  };
})(window.BurnIT);
