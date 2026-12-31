"use strict";

// Plays the tower's voice, by default through a narrow, slightly overdriven
// radio channel with a key click, hiss and a short tail of static.
const radio = (() => {
  let context, current, latest, meter;
  let playing = 0;
  let on = true;

  function wake() {
    context ??= new AudioContext();
    return context.resume();
  }

  function filter(type, frequency) {
    const node = context.createBiquadFilter();
    node.type = type;
    node.frequency.value = frequency;
    return node;
  }

  function noise(seconds) {
    const buffer = context.createBuffer(1, Math.ceil(seconds * context.sampleRate), context.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    const source = context.createBufferSource();
    source.buffer = buffer;
    return source;
  }

  function chain(...nodes) {
    nodes.reduce((from, to) => from.connect(to));
    return nodes[0];
  }

  function overdrive() {
    const node = context.createWaveShaper();
    node.curve = Float32Array.from({ length: 1024 }, (_, i) => Math.tanh(((i / 512) - 1) * 2.6));
    return node;
  }

  function stop() {
    current?.forEach((source) => { try { source.stop(); } catch { /* already over */ } });
    current = null;
    latest = null;
  }

  // Takes the line in pieces, so the first sentence can go out while the rest is still on its way.
  async function play(pieces, spoken = () => {}) {
    await wake();
    stop();
    const turn = (latest = {});
    const first = await context.decodeAudioData((await pieces[0]).slice(0));
    if (turn !== latest) return;

    const out = context.createGain();
    out.gain.value = on ? 0.8 : 1;
    meter = context.createAnalyser();
    meter.fftSize = 512;
    out.connect(meter).connect(context.destination);
    const entrance = on
      ? chain(filter("highpass", 320), filter("highpass", 320), filter("lowpass", 2900), overdrive(), filter("lowpass", 3200), out)
      : out;
    const sources = (current = []);
    const start = context.currentTime + 0.05;
    let end = start + (on ? 0.16 : 0);

    function add(buffer, index) {
      const voice = context.createBufferSource();
      voice.buffer = buffer;
      voice.connect(entrance);
      const at = Math.max(end, context.currentTime + 0.02);
      voice.start(at);
      end = at + buffer.duration;
      spoken(index, at - context.currentTime, buffer.duration);
      sources.push(voice);
      playing++;
      voice.addEventListener("ended", () => playing--);
    }

    let level;
    if (on) {
      const hiss = noise(2);
      hiss.loop = true;
      level = context.createGain();
      level.gain.setValueAtTime(0.16, start);
      level.gain.exponentialRampToValueAtTime(0.018, start + 0.05);
      chain(hiss, filter("bandpass", 1500), level, out);
      hiss.start(start);
      sources.push(hiss);
    }

    add(first, 0);
    try {
      for (const [i, piece] of pieces.slice(1).entries()) {
        const buffer = await context.decodeAudioData((await piece).slice(0));
        if (turn !== latest) return;
        add(buffer, i + 1);
      }
    } finally {
      if (on && turn === latest) {
        const over = Math.max(end, context.currentTime);
        level.gain.setValueAtTime(0.018, over);
        level.gain.linearRampToValueAtTime(0.15, over + 0.03);
        level.gain.setValueAtTime(0.15, over + 0.17);
        level.gain.linearRampToValueAtTime(0, over + 0.2);
        sources.find((s) => s.loop).stop(over + 0.25);
      }
    }
  }

  return {
    wake,
    play,
    stop,
    // How loud the tower is right now, or null when it is quiet.
    level() {
      if (!playing) return null;
      const wave = new Float32Array(meter.fftSize);
      meter.getFloatTimeDomainData(wave);
      return Math.sqrt(wave.reduce((sum, v) => sum + v * v, 0) / wave.length);
    },
    toggle() { on = !on; return on; },
    get context() { return context; },
  };
})();
