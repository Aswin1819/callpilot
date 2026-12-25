/**
 * Where the browser finds the CallPilot backend.
 *
 * NEXT_PUBLIC_* variables are inlined into the client bundle at build time,
 * so changing them requires a rebuild (or a restart of `next dev`).
 */

/** FastAPI REST API (campaigns, calls, compliance, DNC). */
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8106").replace(/\/$/, "");

/** Voice server websocket base, e.g. ws://localhost:8206. */
export const VOICE_WS_URL = (process.env.NEXT_PUBLIC_VOICE_URL ?? "ws://localhost:8206").replace(/\/$/, "");

/** Same voice server over HTTP (used for /sim/utterance). Derived from the ws URL. */
export const VOICE_HTTP_URL = VOICE_WS_URL.replace(/^ws(s?):\/\//, "http$1://");
