/**
 * Minimal WAV (RIFF, PCM 16-bit) parser that returns 16 kHz mono Int16 samples.
 *
 * The voice server's /sim/utterance already returns 16 kHz mono PCM16, so the
 * fast path is a straight copy. Other rates/channel counts are mixed down and
 * resampled with the same box-average approach as the mic worklet.
 */
export function wavToPcm16k(buf: ArrayBuffer): Int16Array {
  const view = new DataView(buf);
  const tag = (off: number) => String.fromCharCode(...new Uint8Array(buf, off, 4));
  if (tag(0) !== "RIFF" || tag(8) !== "WAVE") throw new Error("Not a WAV file");

  let channels = 1;
  let rate = 16000;
  let bits = 16;
  let dataOff = -1;
  let dataLen = 0;

  // Walk the RIFF chunks: "fmt " describes the format, "data" holds samples.
  let off = 12;
  while (off + 8 <= buf.byteLength) {
    const id = tag(off);
    const size = view.getUint32(off + 4, true);
    if (id === "fmt ") {
      channels = view.getUint16(off + 10, true);
      rate = view.getUint32(off + 12, true);
      bits = view.getUint16(off + 22, true);
    } else if (id === "data") {
      dataOff = off + 8;
      dataLen = Math.min(size, buf.byteLength - dataOff);
      break;
    }
    off += 8 + size + (size % 2); // chunks are word-aligned
  }
  if (dataOff < 0) throw new Error("WAV has no data chunk");
  if (bits !== 16) throw new Error(`Unsupported WAV bit depth: ${bits}`);

  const frames = Math.floor(dataLen / (2 * channels));
  // Fast path: already what the server wants.
  if (channels === 1 && rate === 16000) {
    return new Int16Array(buf.slice(dataOff, dataOff + frames * 2));
  }

  // Slow path: mix to mono, then box-average down/up to 16 kHz.
  const ratio = rate / 16000;
  const outLen = Math.floor(frames / ratio);
  const out = new Int16Array(outLen);
  for (let o = 0; o < outLen; o++) {
    const start = Math.floor(o * ratio);
    const end = Math.max(start + 1, Math.floor((o + 1) * ratio));
    let sum = 0;
    let n = 0;
    for (let f = start; f < end && f < frames; f++) {
      for (let c = 0; c < channels; c++) sum += view.getInt16(dataOff + (f * channels + c) * 2, true);
      n += channels;
    }
    out[o] = n ? Math.round(sum / n) : 0;
  }
  return out;
}
