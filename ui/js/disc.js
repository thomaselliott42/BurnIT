/* Drawing the discs.

   A CD is written from the centre outwards at a constant speed along the groove, so each
   minute of music takes the same AREA of disc, not the same width. The radius for a
   point in time therefore grows with the square root of the time. */
(function (B) {
  'use strict';

  var INNER = 38; // % of the radius where music starts (inside is the clear hub)
  var OUTER = 96; // % of the radius where the music area ends

  function radius(t, capacity) {
    var share = Math.max(0, Math.min(1, capacity > 0 ? t / capacity : 0));
    return Math.sqrt(INNER * INNER + (OUTER * OUTER - INNER * INNER) * share);
  }
  function pct(v) { return v.toFixed(2) + '%'; }

  /* segments: [{start, end, color, pale, upTo}] in seconds.
     pale draws the ring faintly (not downloaded / not written yet).
     upTo (optional) draws it solid only as far as that time, faint after. */
  function grooves(segments, capacity, extraStops) {
    var stops = ['transparent 0 ' + INNER + '%'];
    var last = INNER;
    segments.forEach(function (s) {
      if (s.start >= capacity) { return; }
      var a = radius(s.start, capacity);
      var b = radius(Math.min(s.end, capacity), capacity);
      var line = Math.max(a, b - 0.7);
      var solid = s.color, faint = s.color + '55';
      if (s.upTo !== undefined && s.upTo !== null) {
        var m = Math.max(a, Math.min(line, radius(s.upTo, capacity)));
        stops.push(solid + ' ' + pct(a) + ' ' + pct(m));
        stops.push(faint + ' ' + pct(m) + ' ' + pct(line));
      } else {
        stops.push((s.pale ? faint : solid) + ' ' + pct(a) + ' ' + pct(line));
      }
      stops.push('#FFFFFF ' + pct(line) + ' ' + pct(b));
      last = b;
    });
    (extraStops || []).forEach(function (x) { stops.push(x); });
    stops.push('transparent ' + pct(Math.max(last, INNER)) + ' 100%');
    return 'radial-gradient(circle closest-side, ' + stops.join(', ') + ')';
  }

  /* Where to put the laser dot: a % of the disc's width, on the right-hand side. */
  function laserLeft(t, capacity) { return 50 + radius(t, capacity) / 2; }

  /* Segments for a disc's tracks, from the start/end times Python worked out. */
  function segmentsFor(tracks, opts) {
    opts = opts || {};
    return tracks.filter(function (t) { return t.start !== null && t.start !== undefined; }).map(function (t) {
      return {
        start: t.start,
        end: t.end,
        color: B.color(t.color),
        pale: opts.paleUnlessReady ? t.status !== 'ready' : false,
        upTo: opts.upTo
      };
    });
  }

  /* A cover: four quadrants of simple shapes in the first four tracks' colours. Each shape is
     [left, top, width, height] in % of its quadrant, and round (a circle), arch (round at the
     top) or plain. The collage draws them with CSS; coverImage paints the same on a canvas. */
  var SHAPES = [
    [20, 48, 60, 60, 'round'],
    [0, 62, 100, 16, ''],
    [28, 22, 46, 46, 'round'],
    [0, 0, 50, 100, ''],
    [20, 26, 60, 74, 'arch'],
    [52, 12, 32, 32, 'round']
  ];
  var GROUNDS = ['#23265E', '#2B1E5C', '#161827', '#F6E7C8', '#FF7A59', '#5C7A99', '#B74BFF', '#7ED6C1'];

  function seedOf(text) {
    var h = 0;
    text = String(text || '');
    for (var i = 0; i < text.length; i++) { h = (h * 31 + text.charCodeAt(i)) % 1000003; }
    return h;
  }

  /* The four quadrants: their background, shape and colour. */
  function quarters(colors, seed) {
    var cs = (colors && colors.length ? colors : [0, 1, 2, 3]).slice(0, 4);
    var k = seedOf(seed);
    while (cs.length < 4) { cs.push(cs.length); }
    return cs.map(function (c, i) {
      var n = (Number(c) || 0) + i * 3 + k;
      return { ground: GROUNDS[n % GROUNDS.length], shape: SHAPES[n % SHAPES.length], color: B.color(c) };
    });
  }

  function shapeCss(s) {
    return 'left:' + s[0] + '%;top:' + s[1] + '%;width:' + s[2] + '%;height:' + s[3] + '%' +
      (s[4] === 'round' ? ';border-radius:50%' : s[4] === 'arch' ? ';border-radius:999px 999px 0 0' : '');
  }

  function collage(colors, hole, seed) {
    var html = quarters(colors, seed).map(function (q) {
      return '<div class="q" style="background:' + q.ground + '">' +
        '<div class="s" style="' + shapeCss(q.shape) + ';background:' + q.color + '"></div></div>';
    }).join('');
    return '<div class="collage" aria-hidden="true" style="--hole:' + (hole || '#FFFFFF') + '">' + html +
      '<div class="sheen"></div><div class="hub"></div></div>';
  }

  /* The cover as a square PNG (a data: URL), size pixels across: the collage's four quadrants,
     without the disc's hole and shine, to save or print on a case insert. */
  function coverImage(colors, seed, size) {
    var canvas = document.createElement('canvas'), q = size / 2;
    canvas.width = canvas.height = size;
    var g = canvas.getContext('2d');
    quarters(colors, seed).forEach(function (part, i) {
      var x0 = (i % 2) * q, y0 = Math.floor(i / 2) * q, s = part.shape;
      var x = x0 + s[0] / 100 * q, y = y0 + s[1] / 100 * q, w = s[2] / 100 * q, h = s[3] / 100 * q;
      g.save();
      g.beginPath();
      g.rect(x0, y0, q, q);
      g.clip();
      g.fillStyle = part.ground;
      g.fillRect(x0, y0, q, q);
      g.fillStyle = part.color;
      g.beginPath();
      if (s[4] === 'round') {
        g.ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0, 0, 2 * Math.PI);
      } else if (s[4] === 'arch') {  // as CSS draws 999px corners: as round as the width allows
        var r = Math.min(w / 2, h);
        g.moveTo(x, y + h);
        g.lineTo(x, y + r);
        g.arc(x + r, y + r, r, Math.PI, 1.5 * Math.PI);
        g.lineTo(x + w - r, y);
        g.arc(x + w - r, y + r, r, 1.5 * Math.PI, 2 * Math.PI);
        g.lineTo(x + w, y + h);
        g.closePath();
      } else {
        g.rect(x, y, w, h);
      }
      g.fill();
      g.restore();
    });
    return canvas.toDataURL('image/png');
  }

  /* The other way round: how far into the disc's music a point at radius r% is. */
  function timeAt(r, capacity) {
    var share = (r * r - INNER * INNER) / (OUTER * OUTER - INNER * INNER);
    return Math.max(0, Math.min(1, share)) * capacity;
  }

  B.disc = { radius: radius, grooves: grooves, laserLeft: laserLeft, segmentsFor: segmentsFor, collage: collage,
    coverImage: coverImage,
    timeAt: timeAt, INNER: INNER, OUTER: OUTER };
})(window.BurnIT);
