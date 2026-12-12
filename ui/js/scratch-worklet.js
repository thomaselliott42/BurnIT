/* Plays a stretch of audio at whatever speed the disc is being turned, backwards included.
   Runs on the audio thread, so scratching stays smooth while the page is busy. */
class BurnItScratch extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ch = null;
    this.len = 0;
    this.srcRate = sampleRate;
    this.pos = 0;
    this.rate = 0;
    this.target = 0;
    this.gain = 0;
    this.gainTarget = 0;
    this.loop = false;
    this.noise = false;
    this.port.onmessage = (e) => {
      const m = e.data;
      if (m.type === 'load') {
        this.ch = m.channels;
        this.len = m.channels[0].length;
        this.srcRate = m.rate;
        this.pos = Math.max(0, Math.min(this.len - 2, m.pos * m.rate));
        this.loop = !!m.loop;
        this.noise = !!m.noise;
      } else if (m.type === 'rate') {
        this.target = m.value;
      } else if (m.type === 'gain') {
        this.gainTarget = m.value;
      } else if (m.type === 'clear') {
        this.ch = null;
      }
    };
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
      // A record held still is silent, and quiet when it barely moves. Past normal speed
      // it eases off, so 4x plays at about half level. Keep this the same as makeFallback().
      const a = Math.abs(this.rate);
      const g = this.gain * Math.min(1, a * (this.noise ? 0.8 : 1.6)) / (1 + 0.3 * Math.max(0, a - 1));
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
    return true;
  }
}

registerProcessor('burnit-scratch', BurnItScratch);
