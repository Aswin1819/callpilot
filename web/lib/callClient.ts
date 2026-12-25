/**
 * CallClient - the browser "phone" for a CallPilot test call.
 *
 * Framework-free on purpose: React components create one, subscribe to its
 * callbacks and call its methods. Nothing here knows about the UI.
 *
 * AUDIO PATH
 * ----------
 *
 *   Customer -> agent (uplink):
 *     mic --getUserMedia (AEC/NS/AGC on)--> MediaStreamSource
 *         --> AudioWorkletNode "pcm-capture" (public/pcm-capture-worklet.js)
 *             downsamples context rate (48 kHz) -> 16 kHz Int16, 20 ms chunks
 *         --> port.postMessage --> ws.send(binary 640 bytes)
 *
 *     Simulated customer mode skips the mic: fetch a WAV of the line from the
 *     voice server (/sim/utterance, 16 kHz mono), slice it into 20 ms chunks and
 *     send one chunk every 20 ms (real-time pace, like a real mic would), then
 *     ~1 s of silence so the server's VAD decides the customer stopped talking.
 *
 *   Agent -> customer (downlink):
 *     ws binary (PCM16 16 kHz) --> Float32 AudioBuffer (16 kHz; the context
 *     resamples on playback) --> AudioBufferSourceNode scheduled at `playHead`.
 *     Each new chunk starts exactly where the previous one ends, so playback is
 *     gapless even though chunks arrive in bursts.
 *
 *   Barge-in:
 *     When the server hears the customer talk over the agent it sends
 *     {"type":"interrupt"}. We stop every scheduled source immediately and reset
 *     `playHead`, so the agent goes quiet within a few milliseconds instead of
 *     finishing a sentence already buffered in the browser.
 */
import { wavToPcm16k } from "./wav";

// ---------------------------------------------------------------------------
// Protocol types (server -> browser text frames)
// ---------------------------------------------------------------------------

export type Stage = "greeting" | "verifying" | "verified" | "verification_failed" | "ended";

export type ServerEvent =
  | { type: "blocked"; rule: string; reason: string }
  | { type: "error"; detail: string }
  | { type: "call_started"; call_id: number; customer: string; campaign: string }
  | { type: "interrupt" }
  | { type: "transcript"; speaker: "agent" | "customer"; text: string; turn_id?: number }
  | { type: "state"; stage: Stage; verified: boolean; outcome: string | null }
  | { type: "tool"; name: string; args: Record<string, unknown> }
  | { type: "compliance"; kind: string; detail: string; severity: "info" | "warn" | "block" | "violation" }
  | { type: "policy"; policy: Record<string, unknown> }
  | { type: "outcome"; outcome: string; notes: string }
  | { type: "latency"; ttfa_ms: number }
  | { type: "recording"; enabled: boolean }
  | { type: "interrupted"; turn_id: number | null }
  | { type: "ended"; outcome: string | null };

/** Connection lifecycle as seen by the UI. */
export type ConnState = "idle" | "connecting" | "open" | "closed";

export interface CallClientHandlers {
  /** Every JSON event from the server, in order. */
  onEvent?: (ev: ServerEvent) => void;
  onConnState?: (s: ConnState) => void;
  /** Mic RMS level 0..1, ~50 times per second while the mic is on. */
  onMicLevel?: (level: number) => void;
  /** True while agent audio is playing. */
  onAgentSpeaking?: (speaking: boolean) => void;
  /** Customer audio is being sent (mic voice or simulated line). */
  onSimSending?: (sending: boolean) => void;
  /** Client-side problems (mic denied, socket error, fetch failed). */
  onError?: (message: string) => void;
}

export interface CallClientOptions {
  taskId: number | string;
  enforceHours: boolean;
  /** ws://host:port of the voice server. */
  voiceWsUrl: string;
  /** http://host:port of the voice server (for /sim/utterance). */
  voiceHttpUrl: string;
  handlers: CallClientHandlers;
}

const SAMPLE_RATE = 16000;
const CHUNK_SAMPLES = 320; // 20 ms at 16 kHz -> 640 bytes
const CHUNK_MS = 20;
/** Small lead so the first chunk isn't scheduled in the past. */
const PLAYBACK_LEAD_S = 0.05;

export class CallClient {
  private ws: WebSocket | null = null;
  private ctx: AudioContext | null = null;

  // Downlink playback state
  private playHead = 0; // AudioContext time where the next agent chunk should start
  private sources = new Set<AudioBufferSourceNode>();
  private agentSpeaking = false;

  // Uplink mic state
  private micStream: MediaStream | null = null;
  private micSource: MediaStreamAudioSourceNode | null = null;
  private micNode: AudioWorkletNode | null = null;
  private micSink: GainNode | null = null;
  private micMuted = false; // muted while a simulated line is streaming

  // Simulated-audio streaming
  private simAbort: AbortController | null = null;

  constructor(private readonly opts: CallClientOptions) {}

  // -------------------------------------------------------------------------
  // Lifecycle
  // -------------------------------------------------------------------------

  /**
   * Opens the AudioContext and the websocket. Must be called from a user
   * gesture (click) - browsers refuse to start audio otherwise.
   */
  async start(): Promise<void> {
    if (this.ws) return;
    this.ctx = new AudioContext();
    await this.ctx.resume();
    this.playHead = this.ctx.currentTime;

    const url = `${this.opts.voiceWsUrl}/ws/call/${this.opts.taskId}?enforce_hours=${this.opts.enforceHours}`;
    this.setConn("connecting");
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer"; // binary frames arrive as ArrayBuffer, not Blob
    this.ws = ws;

    ws.onopen = () => this.setConn("open");
    ws.onmessage = (msg) => this.handleMessage(msg.data);
    ws.onerror = () => this.opts.handlers.onError?.(`Voice server connection failed (${this.opts.voiceWsUrl}).`);
    ws.onclose = () => {
      this.setConn("closed");
      this.stopMic();
      this.cancelSimulated();
    };
  }

  /** Politely ask the server to end the call; it replies with "ended" and closes. */
  hangup(): void {
    this.sendJson({ type: "hangup" });
    this.stopMic();
    this.cancelSimulated();
    // If the server doesn't close within 3 s, close from our side.
    const ws = this.ws;
    setTimeout(() => {
      if (ws && ws.readyState === WebSocket.OPEN) ws.close();
    }, 3000);
  }

  /** Tear everything down immediately (component unmount). */
  dispose(): void {
    this.cancelSimulated();
    this.stopMic();
    this.flushPlayback();
    if (this.ws && this.ws.readyState <= WebSocket.OPEN) {
      // Tell the server it was a hang-up rather than a dropped connection.
      this.sendJson({ type: "hangup" });
      this.ws.close();
    }
    this.ws = null;
    void this.ctx?.close();
    this.ctx = null;
  }

  get isOpen(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  // -------------------------------------------------------------------------
  // Customer input
  // -------------------------------------------------------------------------

  /** Typed reply: bypasses speech recognition on the server. */
  sendText(text: string): void {
    this.sendJson({ type: "user_text", text });
  }

  /** Start streaming the microphone. */
  async startMic(): Promise<void> {
    if (!this.ctx || this.micNode) return;
    try {
      this.micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          // Echo cancellation matters: without it the agent's own voice from
          // the speakers would be heard as the customer and trigger barge-in.
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch (e) {
      this.opts.handlers.onError?.(`Microphone unavailable: ${(e as Error).message}`);
      throw e;
    }
    await this.ctx.audioWorklet.addModule("/pcm-capture-worklet.js");
    this.micSource = this.ctx.createMediaStreamSource(this.micStream);
    this.micNode = new AudioWorkletNode(this.ctx, "pcm-capture");
    this.micNode.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; level: number }>) => {
      this.opts.handlers.onMicLevel?.(e.data.level);
      if (!this.micMuted && this.isOpen) this.ws!.send(e.data.pcm);
    };
    // A worklet only runs if it is part of a graph that reaches the
    // destination; route it through a muted gain so we don't hear ourselves.
    this.micSink = this.ctx.createGain();
    this.micSink.gain.value = 0;
    this.micSource.connect(this.micNode).connect(this.micSink).connect(this.ctx.destination);
  }

  stopMic(): void {
    this.micSource?.disconnect();
    this.micNode?.disconnect();
    this.micSink?.disconnect();
    if (this.micNode) this.micNode.port.onmessage = null;
    this.micStream?.getTracks().forEach((t) => t.stop());
    this.micStream = this.micSource = this.micNode = this.micSink = null;
    this.opts.handlers.onMicLevel?.(0);
  }

  get micOn(): boolean {
    return this.micNode !== null;
  }

  /**
   * "Simulated customer audio": synthesize `text` in a customer voice on the
   * voice server and stream it up exactly like mic audio. Exercises the full
   * STT -> agent -> TTS path without a microphone. Resolves when done.
   */
  async sendSimulatedUtterance(text: string, playLocally = true): Promise<void> {
    if (!this.isOpen || !this.ctx) return;
    this.cancelSimulated();
    const abort = new AbortController();
    this.simAbort = abort;

    let pcm: Int16Array;
    try {
      const res = await fetch(`${this.opts.voiceHttpUrl}/sim/utterance?text=${encodeURIComponent(text)}`, {
        signal: abort.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      pcm = wavToPcm16k(await res.arrayBuffer());
    } catch (e) {
      if (!abort.signal.aborted)
        this.opts.handlers.onError?.(`Could not synthesize customer line: ${(e as Error).message}`);
      return;
    }

    // Let the user hear what "the customer" says, too (doesn't go to the server).
    if (playLocally) this.playLocal(pcm);

    // Pause the mic so two customer streams don't interleave.
    this.micMuted = true;
    this.opts.handlers.onSimSending?.(true);
    try {
      const silence = new Int16Array(CHUNK_SAMPLES);
      const totalChunks = Math.ceil(pcm.length / CHUNK_SAMPLES) + 50; // + 50 x 20 ms = 1 s silence
      const t0 = performance.now();
      for (let i = 0; i < totalChunks; i++) {
        if (abort.signal.aborted || !this.isOpen) break;
        let chunk: Int16Array;
        if (i * CHUNK_SAMPLES < pcm.length) {
          chunk = new Int16Array(CHUNK_SAMPLES); // zero-padded last chunk
          chunk.set(pcm.subarray(i * CHUNK_SAMPLES, (i + 1) * CHUNK_SAMPLES));
        } else {
          chunk = silence;
        }
        this.ws!.send(chunk.buffer.slice(0));
        // Pace against the wall clock (not just "sleep 20 ms") so timer
        // jitter doesn't accumulate into drift.
        const wait = t0 + (i + 1) * CHUNK_MS - performance.now();
        if (wait > 0) await sleep(wait);
      }
    } finally {
      if (this.simAbort === abort) this.simAbort = null;
      this.micMuted = false;
      this.opts.handlers.onSimSending?.(false);
    }
  }

  cancelSimulated(): void {
    this.simAbort?.abort();
    this.simAbort = null;
  }

  // -------------------------------------------------------------------------
  // Internals
  // -------------------------------------------------------------------------

  private setConn(s: ConnState) {
    this.opts.handlers.onConnState?.(s);
  }

  private sendJson(obj: unknown) {
    if (this.isOpen) this.ws!.send(JSON.stringify(obj));
  }

  private handleMessage(data: ArrayBuffer | string) {
    if (data instanceof ArrayBuffer) {
      this.playAgentPcm(new Int16Array(data));
      return;
    }
    let ev: ServerEvent;
    try {
      ev = JSON.parse(data) as ServerEvent;
    } catch {
      return; // ignore malformed frames
    }
    if (ev.type === "interrupt") this.flushPlayback(); // barge-in: silence the agent now
    this.opts.handlers.onEvent?.(ev);
  }

  /** Converts Int16 to a Float32 AudioBuffer at 16 kHz. */
  private toBuffer(pcm: Int16Array): AudioBuffer {
    const buf = this.ctx!.createBuffer(1, pcm.length, SAMPLE_RATE);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
    return buf;
  }

  /** Schedule one chunk of agent audio right after the previous one. */
  private playAgentPcm(pcm: Int16Array) {
    if (!this.ctx || pcm.length === 0) return;
    const src = this.ctx.createBufferSource();
    src.buffer = this.toBuffer(pcm);
    src.connect(this.ctx.destination);

    // If we fell behind (network gap), restart slightly in the future;
    // otherwise butt this chunk against the end of the last one.
    const now = this.ctx.currentTime;
    if (this.playHead < now + 0.005) this.playHead = now + PLAYBACK_LEAD_S;
    src.start(this.playHead);
    this.playHead += src.buffer.duration;

    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      if (this.sources.size === 0) this.setSpeaking(false);
    };
    this.setSpeaking(true);
  }

  /** Stop and forget all scheduled agent audio (barge-in / teardown). */
  private flushPlayback() {
    for (const s of this.sources) {
      s.onended = null;
      try {
        s.stop();
      } catch {
        /* already stopped */
      }
    }
    this.sources.clear();
    if (this.ctx) this.playHead = this.ctx.currentTime;
    this.setSpeaking(false);
  }

  /** Play customer audio locally (simulated mode), independent of agent playback. */
  private playLocal(pcm: Int16Array) {
    if (!this.ctx) return;
    const src = this.ctx.createBufferSource();
    src.buffer = this.toBuffer(pcm);
    const gain = this.ctx.createGain();
    gain.gain.value = 0.6;
    src.connect(gain).connect(this.ctx.destination);
    src.start();
  }

  private setSpeaking(v: boolean) {
    if (v !== this.agentSpeaking) {
      this.agentSpeaking = v;
      this.opts.handlers.onAgentSpeaking?.(v);
    }
  }
}

function sleep(ms: number) {
  return new Promise<void>((r) => setTimeout(r, ms));
}
