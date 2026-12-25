# CallPilot web UI

Next.js (App Router, TypeScript, Tailwind) front end for CallPilot, the outbound voice agent for insurance follow-up calls.
Use it to run campaigns, place **test** calls from the browser (the browser is the customer's phone), run simulated callees,
review calls, and audit compliance.

> Test calls only. CallPilot never dials real phone numbers. Telephony is a browser stub.

## Run it

You need the backend running first (see the repo root): the API on `:8106` and the voice server on `:8206`.

```bash
cd web
npm install
npm run dev        # http://localhost:3106
```

Production:

```bash
npm run build
npm start          # next start -p 3106
```

Docker (multi-stage, Node 22 Alpine, standalone output):

```bash
docker build -t callpilot-web .
docker run -p 3106:3106 callpilot-web
```

If the API is not reachable, every page shows "Start the API: see README" instead of data.

## Environment variables

The browser reads both values, so they are baked in at build time (for Docker, pass `--build-arg`). Copy `.env.example` to `.env.local` to override them.

| Variable                | Default                 | Purpose                                                                             |
| ----------------------- | ----------------------- | ----------------------------------------------------------------------------------- |
| `NEXT_PUBLIC_API_URL`   | `http://localhost:8106` | FastAPI REST API                                                                    |
| `NEXT_PUBLIC_VOICE_URL` | `ws://localhost:8206`   | Voice server websocket. The `http://` form is derived from it for `/sim/utterance`. |

The API must allow CORS from `http://localhost:3106`. The backend does this already.

## Pages

| Route             | What it does                                                                                                                         |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `/`               | Dashboard: KPI tiles, active providers, campaigns with status/outcome bars, new-campaign form, recent calls                          |
| `/campaigns/[id]` | Call queue with the pre-call gate decision for each task, run/pause, a calling-hours toggle, "Call next eligible", simulated callees |
| `/call/[taskId]`  | Live browser call: microphone, simulated customer audio, or typing; transcript, stage, compliance and tool feeds, barge-in           |
| `/calls`          | All calls                                                                                                                            |
| `/calls/[id]`     | Call review: recording, redacted transcript, TTFA per turn, outcome, callbacks, stubbed follow-up links, compliance timeline         |
| `/compliance`     | Compliance event log (filter by severity and kind prefix), summary counts, DNC list with an add form, guardrail explainer            |

## File map

```
web/
├─ app/
│  ├─ layout.tsx                 nav, footer ("test calls only"), skip link
│  ├─ globals.css                design tokens (primitive → semantic → component), Inter, focus ring
│  ├─ page.tsx + Dashboard.tsx   /
│  ├─ campaigns/[id]/            page.tsx + CampaignDetail.tsx
│  ├─ call/[taskId]/             page.tsx + LiveCall.tsx (UI only; audio is in lib/callClient.ts)
│  ├─ calls/                     page.tsx + CallsList.tsx
│  ├─ calls/[id]/                page.tsx + CallReview.tsx
│  └─ compliance/                page.tsx + ComplianceLog.tsx
├─ components/
│  ├─ ui/index.tsx               Card, Badge, Table, EmptyState, ErrorNotice, Skeleton, input class, ...
│  ├─ ui/button.tsx              Button and buttonVariants (shadcn/ui pattern, cva)
│  ├─ icons.tsx                  inline SVG icons (no emoji or text glyphs as icons)
│  ├─ Nav.tsx                    header: logo mark, navigation, mobile menu
│  ├─ ThemeToggle.tsx            light/dark toggle, applied before first paint
│  ├─ CampaignBars.tsx           stacked status/outcome bars and legend
│  └─ CallsTable.tsx             calls table (dashboard and /calls)
├─ lib/
│  ├─ config.ts                  API and voice URLs from env
│  ├─ api.ts                     typed REST client and response types
│  ├─ useApi.ts                  tiny fetch/poll hook
│  ├─ format.ts                  labels, colours, number and date formatting
│  ├─ utils.ts                   cn(): clsx + tailwind-merge
│  ├─ callClient.ts              websocket and audio engine for live calls
│  └─ wav.ts                     WAV -> 16 kHz PCM16 parser
├─ public/pcm-capture-worklet.js AudioWorklet: mic -> 16 kHz Int16 in 20 ms chunks
└─ Dockerfile, .dockerignore, .env.example
```

How the pages are built: each `page.tsx` is a thin server component that renders one client component (`"use client"`). The client component fetches the API from the browser. Routes with URL parameters read them with `useParams()` / `useSearchParams()` inside a `<Suspense>` boundary, which Next 16's Cache Components needs.

## Design system

The shared portfolio system (slate neutrals, Inter, semantic colours, light and dark, WCAG AA) with
an orange accent. All tokens live in `app/globals.css`, in three layers:

1. **Primitives**: the raw palette (`--slate-50` … `--orange-700` …). Only the semantic layer uses them.
2. **Semantic**: what a colour is for, per theme: `background`, `card`, `muted-foreground`, `border`,
   `primary`, and `success` / `warning` / `danger` / `info`, each with `-soft` and `-soft-foreground`
   variants for badges and notices. Tailwind classes such as `bg-card` and `text-danger-soft-foreground`
   map to these through `@theme inline`, so dark mode is just the `.dark` class on `<html>`.
3. **Component**: `--control-height` (40 px, 44 px on touch screens, used by `h-control` /
   `size-control`), `--card-padding`, and the motion durations.

Rules the components follow: no raw colours in components (only token classes); 150–200 ms colour
transitions, turned off under `prefers-reduced-motion`; a visible focus ring on every control;
`cursor: pointer` on everything clickable; SVG icons next to text labels, never colour alone;
status shown as text plus colour. `npm run check:contrast` checks 20 text/background pairs in both
themes against 4.5:1. Light mode uses orange-700, because orange-600 on white is only 3.6:1.

## How the audio path works (`lib/callClient.ts`)

`CallClient` is a plain TypeScript class with callbacks (`onEvent`, `onMicLevel`, `onAgentSpeaking`, ...). React only subscribes to it.

1. **Start.** `start()` runs from the "Start call" click, because browsers allow audio only after a user gesture. It creates an `AudioContext` and opens `ws://…/ws/call/{taskId}?enforce_hours=…` with `binaryType = "arraybuffer"`.

2. **Uplink with the microphone.** `getUserMedia` runs with echo cancellation, noise suppression and auto gain. Echo cancellation keeps the agent's voice from the speakers from being heard as the customer. The stream goes into an `AudioWorkletNode` (`public/pcm-capture-worklet.js`). The worklet runs on the audio thread. It averages groups of input samples to downsample from the context rate (usually 48 kHz) to 16 kHz, converts them to Int16, and posts 320-sample (20 ms, 640 bytes) chunks. The client sends each chunk as a binary websocket frame. The worklet's output goes through a muted gain node to the destination, because a worklet only runs while it is connected to the graph.

3. **Uplink with simulated customer audio.** No microphone is needed. The client fetches `GET /sim/utterance?text=…` from the voice server. This returns a 16 kHz mono WAV in a second voice. `wav.ts` parses it, and the client sends 20 ms chunks every 20 ms, paced against `performance.now()` so the timing does not drift. Then it sends 1 s of silence, so the server's voice activity detection (VAD) ends the turn. This tests the same STT path as a real microphone. The microphone is paused while a line streams, and the line also plays locally so you can hear it.

4. **Uplink with typing.** The client sends `{"type":"user_text","text":…}`. The server skips STT.

5. **Downlink.** Binary frames are agent PCM16 at 16 kHz. Each frame becomes a Float32 `AudioBuffer` at 16 kHz, and the context resamples it on playback. The client schedules each buffer on an `AudioBufferSourceNode` at `playHead`, then moves `playHead` forward by the buffer's duration. Chunks play back to back with no gaps, even when they arrive in bursts. If the network falls behind, `playHead` restarts 50 ms in the future.

6. **Barge-in.** When the customer talks over the agent, the server sends `{"type":"interrupt"}`. The client calls `stop()` on every scheduled source and resets `playHead`, so the agent goes quiet at once and does not finish audio it had already buffered. Later, an `interrupted` event marks that agent turn in the transcript.

7. **End of call.** "Hang up" sends `{"type":"hangup"}`. The server answers with `ended` and closes the socket. If you leave the page, `dispose()` stops the microphone, playback, the socket and the `AudioContext`.

All other text frames (`call_started`, `transcript`, `state`, `tool`, `compliance`, `latency`, `recording`, `outcome`, `blocked`, …) go to `onEvent`. `LiveCall.tsx` turns them into UI state with a reducer.

## Scripts

- `npm run dev`: dev server on port 3106
- `npm run build`: production build (standalone output)
- `npm start`: production server on port 3106
- `npm run lint`: ESLint (Next.js config)
