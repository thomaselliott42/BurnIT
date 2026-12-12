/* Spinning discs that behave like real ones.

   Every disc with data-spin turns with a bit of weight to it: hovering the "Burn a new CD"
   card spins its disc up, and moving away lets it slow down again rather than jumping
   back. Discs with data-grab can be held and turned by hand to scratch through their
   music (see audio.js); let go and they coast back to their resting speed.

   A disc turning at a steady speed is handed to the browser's own animation, which runs
   without waking the page for every frame. Script only steps a disc while its speed is
   changing, and stops altogether once every disc has settled.

   app.js tells this file where music lives on each disc through BurnIT.spin.source. */
(function (B) {
  'use strict';

  var IDLE = 20;        // degrees a second at rest: one turn in 18 s
  var HOVER = 560;      // the hero disc, while the pointer is over its card
  var BURN = 330;       // a disc being burnt
  var SECONDS_PER_TURN = 1.8;
  var discs = [];
  var grabbed = null;
  var calm = false;      // reduced motion: nothing turns by itself
  var burning = false;
  var last = 0;
  var looping = false;
  var canCruise = typeof Element.prototype.animate === 'function';

  function find(el) {
    for (var i = 0; i < discs.length; i++) { if (discs[i].el === el) { return discs[i]; } }
    return null;
  }

  function rest(d) {
    if (calm) { return 0; }
    if (d.kind === 'hero') { return d.hover ? HOVER : IDLE; }
    if (d.kind === 'burning') { return B.spin.burning ? BURN : IDLE * 2; }
    return IDLE;
  }

  function show(d) { d.el.style.transform = 'rotate(' + d.angle.toFixed(2) + 'deg)'; }

  /* Hand a disc that has settled at its resting speed to the browser. */
  function cruise(d, speed) {
    d.vel = speed;
    show(d);
    var anim = null;
    if (speed !== 0) {
      var turn = speed > 0 ? 360 : -360;
      anim = d.el.animate([{ transform: 'rotate(' + d.angle.toFixed(2) + 'deg)' },
        { transform: 'rotate(' + (d.angle + turn).toFixed(2) + 'deg)' }],
      { duration: 360000 / Math.abs(speed), iterations: Infinity });
    }
    d.cruise = { anim: anim, from: d.angle, speed: speed };
  }

  /* Take a disc back from the browser, at the angle it has turned to. */
  function land(d) {
    var c = d.cruise;
    if (!c) { return; }
    d.cruise = null;
    d.vel = c.speed;
    if (c.anim) {
      d.angle = (c.from + c.speed * (c.anim.currentTime || 0) / 1000) % 360000;
      show(d);
      c.anim.cancel();
    }
  }

  /* Something changed how fast discs should turn: step the ones it affects again. */
  function wake() {
    discs.forEach(function (d) { if (d.cruise && d.cruise.speed !== rest(d)) { land(d); } });
    if (!looping) { looping = true; last = performance.now(); requestAnimationFrame(frame); }
  }

  /* Pick up discs added by the latest redraw; forget ones that left the page. */
  function attach(root) {
    discs = discs.filter(function (d) { return document.contains(d.el); });
    (root || document).querySelectorAll('[data-spin]').forEach(function (el) {
      if (find(el)) { return; }
      var d = { el: el, kind: el.getAttribute('data-spin'), angle: Math.random() * 360, vel: IDLE, hover: false, coasting: false, cruise: null };
      d.vel = rest(d);
      discs.push(d);
      if (canCruise) { cruise(d, d.vel); } else { show(d); }
      if (d.kind === 'hero') {
        var card = el.closest('.hero') || el;
        card.addEventListener('pointerenter', function () { d.hover = true; wake(); });
        card.addEventListener('pointerleave', function () { d.hover = false; wake(); });
      }
    });
    if (!canCruise) { wake(); }
  }

  function angleAt(d, e) {
    var r = d.el.getBoundingClientRect();
    var cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    return { angle: Math.atan2(e.clientY - cy, e.clientX - cx) * 180 / Math.PI,
      dist: Math.hypot(e.clientX - cx, e.clientY - cy) / (r.width / 2) };
  }

  function grab(d, e) {
    if (e.button !== 0) { return; }
    var at = angleAt(d, e);
    if (at.dist > 1.02) { return; }  // outside the disc's circle
    land(d);
    grabbed = { disc: d, angle: at.angle, time: performance.now(), x: e.clientX, y: e.clientY, moved: false, vel: 0 };
    d.vel = 0;
    d.coasting = false;
    d.el.classList.add('grabbed');
    try { d.el.setPointerCapture(e.pointerId); } catch (err) { /* fine without capture */ }
    var source = B.spin.source ? B.spin.source(d.el, at.dist) : null;
    B.scratch.grab(source);
    e.preventDefault();
  }

  /* Some web views send presses on a disc inside a button to the button itself, so look
     for a grabbable disc under the pointer rather than trusting the event's target. */
  function under(e) {
    var el = e.target && e.target.closest ? e.target.closest('[data-grab]') : null;
    if (el) { return el; }
    var inner = e.target && e.target.querySelectorAll ? e.target.querySelectorAll('[data-grab]') : [];
    for (var i = 0; i < inner.length; i++) {
      var r = inner[i].getBoundingClientRect();
      if (e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom) { return inner[i]; }
    }
    return null;
  }

  document.addEventListener('pointerdown', function (e) {
    var el = under(e), d = el ? find(el) : null;
    if (d) { grab(d, e); }
  }, true);

  document.addEventListener('pointermove', function (e) {
    if (!grabbed) { return; }
    var d = grabbed.disc, now = performance.now(), at = angleAt(d, e);
    var delta = at.angle - grabbed.angle;
    if (delta > 180) { delta -= 360; } else if (delta < -180) { delta += 360; }
    var dt = Math.max(1, now - grabbed.time) / 1000;
    if (at.dist < 0.12) { delta = 0; }  // the very centre has no sensible direction
    d.angle += delta;
    grabbed.vel = grabbed.vel * 0.55 + (delta / dt) * 0.45;
    grabbed.angle = at.angle;
    grabbed.time = now;
    if (Math.hypot(e.clientX - grabbed.x, e.clientY - grabbed.y) > 6) { grabbed.moved = true; }
    B.scratch.rate(grabbed.vel / 360 * SECONDS_PER_TURN);
    d.el.style.transform = 'rotate(' + d.angle.toFixed(2) + 'deg)';
  });

  function letGo(e) {
    if (!grabbed) { return; }
    var g = grabbed, d = g.disc;
    grabbed = null;
    d.el.classList.remove('grabbed');
    var still = performance.now() - g.time > 90;  // held still before letting go: no throw
    d.vel = still ? 0 : g.vel;
    d.coasting = true;
    wake();
    if (g.moved) {
      // It was a scratch, not a click: keep the card underneath from opening.
      var stop = function (ev) { ev.stopPropagation(); ev.preventDefault(); };
      window.addEventListener('click', stop, { capture: true, once: true });
      setTimeout(function () { window.removeEventListener('click', stop, true); }, 50);
    } else {
      B.scratch.release();
      d.coasting = false;
    }
  }
  document.addEventListener('pointerup', letGo);
  document.addEventListener('pointercancel', letGo);

  function frame(now) {
    var dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;
    var moving = false;
    for (var i = 0; i < discs.length; i++) {
      var d = discs[i];
      if (d.cruise || (grabbed && grabbed.disc === d)) { continue; }
      var target = rest(d);
      // Speeding up is quick; slowing down takes a moment, like a real disc.
      var k = d.coasting ? 1.1 : (Math.abs(target) > Math.abs(d.vel) ? 3.2 : 1.4);
      d.vel += (target - d.vel) * (1 - Math.exp(-dt * k));
      d.angle = (d.angle + d.vel * dt) % 360000;
      d.el.style.transform = 'rotate(' + d.angle.toFixed(2) + 'deg)';
      if (d.coasting) {
        var speed = d.vel / 360 * SECONDS_PER_TURN;
        var loud = Math.max(0, Math.min(1, (Math.abs(d.vel) - Math.abs(target) - 20) / 160));
        B.scratch.coast(speed, loud);
        if (loud <= 0) { d.coasting = false; B.scratch.release(); }
      }
      // Within 1% of its resting speed: nobody can see the difference, so let it cruise.
      if (canCruise && !d.coasting && Math.abs(target - d.vel) <= Math.max(0.5, Math.abs(target) * 0.01)) {
        cruise(d, target);
      } else {
        moving = true;
      }
    }
    if (moving) { requestAnimationFrame(frame); } else { looping = false; }
  }

  B.spin = {
    attach: attach,
    source: null,  // set by app.js: function (el, distanceFromCentre 0..1) -> {key, at, seed} | null
    calm: function (on) {
      if (calm !== !!on) { calm = !!on; wake(); }
    },
    grabbing: function () { return !!grabbed; }
  };
  /* app.js sets this while the laser is on: the disc on the burning screen speeds up. */
  Object.defineProperty(B.spin, 'burning', {
    get: function () { return burning; },
    set: function (on) {
      if (burning !== !!on) { burning = !!on; wake(); }
    }
  });
})(window.BurnIT);
