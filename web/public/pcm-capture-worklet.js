/**
 * AudioWorklet processor: microphone Float32 at the AudioContext rate
 * (usually 48 kHz or 44.1 kHz) -> 16 kHz PCM16 mono, posted in 20 ms chunks.
 *
 * Runs on the audio rendering thread, so it must stay allocation-light.
 * Loaded by lib/callClient.ts via audioContext.audioWorklet.addModule().
 *
 * Messages posted to the main thread:
 *   { pcm: ArrayBuffer (640 bytes = 320 Int16 samples = 20 ms), level: number 0..1 }
 */
const TARGET_RATE = 16000;
const CHUNK_SAMPLES = 320; // 20 ms at 16 kHz

class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    // `sampleRate` is a global in AudioWorkletGlobalScope (the context's rate).
    this.ratio = sampleRate / TARGET_RATE; // e.g. 3.0 for 48 kHz, 2.75625 for 44.1 kHz
    // Box-filter downsampler state: average every `ratio` input samples into
    // one output sample. Averaging is a cheap low-pass that avoids the worst
    // aliasing; plenty for speech recognition.
    this.acc = 0; // how many input samples are in the current average
    this.sum = 0;
    this.count = 0;
    this.out = new Int16Array(CHUNK_SAMPLES);
    this.outIdx = 0;
    this.sqSum = 0; // for the level meter (RMS over the chunk)
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) return true; // no mic yet; keep alive
    const ch = input[0]; // mono: first channel only

    for (let i = 0; i < ch.length; i++) {
      this.sum += ch[i];
      this.count++;
      this.acc += 1;
      if (this.acc >= this.ratio) {
        // Emit one 16 kHz sample. Carrying the fractional remainder keeps the
        // average output rate exact for non-integer ratios (44.1 kHz).
        this.acc -= this.ratio;
        const v = Math.max(-1, Math.min(1, this.sum / this.count));
        this.sum = 0;
        this.count = 0;
        this.sqSum += v * v;
        this.out[this.outIdx++] = v < 0 ? v * 0x8000 : v * 0x7fff;
        if (this.outIdx === CHUNK_SAMPLES) {
          const level = Math.sqrt(this.sqSum / CHUNK_SAMPLES);
          // Copy then transfer the buffer (zero-copy to the main thread).
          const chunk = this.out.slice(0);
          this.port.postMessage({ pcm: chunk.buffer, level }, [chunk.buffer]);
          this.outIdx = 0;
          this.sqSum = 0;
        }
      }
    }
    return true; // keep the processor running
  }
}

registerProcessor("pcm-capture", PcmCaptureProcessor);
