/* Plays a stretch of audio at whatever speed the disc is being turned, backwards included.
   Runs on the audio thread, so scratching stays smooth while the page is busy.

   Music comes in stretches of a track (`start` is where the stretch begins in the track).
   The player says where the needle is, so the page can fetch the next stretch before this
   one runs out, and 'swap' hands it over without a gap. makeFallback() in audio.js does the
   same for web views without AudioWorklet: keep the two in step. */
class BurnItScratch extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ch = null;
    this.len = 0;
    this.srcRate = sampleRate;
    this.start = 0;
    this.key = null;
    this.id = 0;  // which load this is: the page ignores reports about an earlier one
    this.pos = 0;
    this.rate = 0;
    this.target = 0;
    this.gain = 0;
    this.gainTarget = 0;
    this.loop = false;
    this.noise = false;
    this.tick = 0;
    this.port.onmessage = (e) => this.message(e.data);
  }

  /* Seconds into the track at the needle. */
  at() {
    return this.start + this.pos / this.srcRate;
  }

  message(m) {
    if (m.type === 'load' || m.type === 'swap') {
      const len = m.channels[0].length;
      let pos;
      if (m.type === 'swap') {
        if (!this.ch || this.loop || m.key !== this.key) return;
        pos = (this.at() - m.start) * m.rate;
        if (pos < 0 || pos > len - 2) return;  // doesn't reach the needle: keep what's playing
      } else {
        pos = Math.max(0, Math.min(len - 2, ((m.pos || 0) - (m.start || 0)) * m.rate));
        this.loop = !!m.loop;
        this.noise = !!m.noise;
        this.key = m.key || null;
        this.id = m.id || 0;
      }
      this.ch = m.channels;
      this.len = len;
      this.srcRate = m.rate;
      this.start = m.start || 0;
      this.pos = pos;
      if (!this.loop) this.report(true);
    } else if (m.type === 'seek') {
      if (!this.ch || this.loop) return;
      this.pos = Math.max(0, Math.min(this.len - 2, (m.pos - this.start) * this.srcRate));
      this.report(false);
    } else if (m.type === 'rate') {
      this.target = m.value;
    } else if (m.type === 'gain') {
      this.gainTarget = m.value;
    } else if (m.type === 'clear') {
      this.ch = null;
      this.key = null;
    }
  }

  report(held) {
    if (held) this.port.postMessage({ type: 'held', id: this.id, key: this.key, start: this.start, end: this.start + this.len / this.srcRate });
    this.port.postMessage({ type: 'at', id: this.id, value: this.at() });
  }

  process(inputs, outputs) {
    const out = outputs[0];
    const n = out[0].length;
    if (!this.ch || this.len < 4) {
      for (const c of out) c.fill(0);
      return true;
    }
    const step = this.srcRate / sampleRate;
    const L = this.ch[0];
    const R = this.ch[1] || L;
    for (let i = 0; i < n; i++) {
      this.rate += (this.target - this.rate) * 0.003;
      this.gain += (this.gainTarget - this.gain) * 0.002;
      // A record held still is silent. Music comes up to full level by a third of its speed,
      // and sped up keeps most of it (4x plays at about three quarters), so it stays louder
      // than the spin sound, which is quiet when it barely moves and eases off past normal
      // speed (4x at about half). Keep this the same as makeFallback().
      const a = Math.abs(this.rate);
      const g = this.gain * (this.noise
        ? Math.min(1, a * 0.8) / (1 + 0.3 * Math.max(0, a - 1))
        : Math.min(1, a * 3) / (1 + 0.1 * Math.max(0, a - 1)));
      let i0 = Math.floor(this.pos);
      const f = this.pos - i0;
      let i1 = i0 + 1;
      if (this.loop) {
        i0 = ((i0 % this.len) + this.len) % this.len;
        i1 = (i0 + 1) % this.len;
      }
      let l = 0;
      let r = 0;
      if (i0 >= 0 && i1 < this.len) {
        l = L[i0] + (L[i1] - L[i0]) * f;
        r = R[i0] + (R[i1] - R[i0]) * f;
      }
      out[0][i] = l * g;
      if (out[1]) out[1][i] = r * g;
      this.pos += this.rate * step;
      if (!this.loop) {
        if (this.pos < 0) this.pos = 0;
        else if (this.pos > this.len - 2) this.pos = this.len - 2;
      }
    }
    // Ten times a second while music can be heard: where the needle is.
    if (!this.loop && (this.gain > 0.001 || this.gainTarget > 0) && ++this.tick * n >= sampleRate * 0.1) {
      this.tick = 0;
      this.report(false);
    }
    return true;
  }
}

registerProcessor('burnit-scratch', BurnItScratch);
