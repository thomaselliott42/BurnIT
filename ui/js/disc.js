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

  /* A cover: four quadrants of simple shapes in the first four tracks' colours. */
  var SHAPES = [
    'left:20%;top:48%;width:60%;height:60%;border-radius:50%',
    'left:0;top:62%;width:100%;height:16%',
    'left:28%;top:22%;width:46%;height:46%;border-radius:50%',
    'left:0;top:0;width:50%;height:100%',
    'left:20%;top:26%;width:60%;height:74%;border-radius:999px 999px 0 0',
    'left:52%;top:12%;width:32%;height:32%;border-radius:50%'
  ];
  var GROUNDS = ['#23265E', '#2B1E5C', '#161827', '#F6E7C8', '#FF7A59', '#5C7A99', '#B74BFF', '#7ED6C1'];

  function seedOf(text) {
    var h = 0;
    text = String(text || '');
    for (var i = 0; i < text.length; i++) { h = (h * 31 + text.charCodeAt(i)) % 1000003; }
    return h;
  }

  function collage(colors, hole, seed) {
    var cs = (colors && colors.length ? colors : [0, 1, 2, 3]).slice(0, 4);
    var k = seedOf(seed);
    while (cs.length < 4) { cs.push(cs.length); }
    var html = cs.map(function (c, i) {
      var n = (Number(c) || 0) + i * 3 + k;
      return '<div class="q" style="background:' + GROUNDS[n % GROUNDS.length] + '">' +
        '<div class="s" style="' + SHAPES[n % SHAPES.length] + ';background:' + B.color(c) + '"></div></div>';
    }).join('');
    return '<div class="collage" aria-hidden="true" style="--hole:' + (hole || '#FFFFFF') + '">' + html +
      '<div class="sheen"></div><div class="hub"></div></div>';
  }

  /* The other way round: how far into the disc's music a point at radius r% is. */
  function timeAt(r, capacity) {
    var share = (r * r - INNER * INNER) / (OUTER * OUTER - INNER * INNER);
    return Math.max(0, Math.min(1, share)) * capacity;
  }

  B.disc = { radius: radius, grooves: grooves, laserLeft: laserLeft, segmentsFor: segmentsFor, collage: collage,
    timeAt: timeAt, INNER: INNER, OUTER: OUTER };
})(window.BurnIT);
