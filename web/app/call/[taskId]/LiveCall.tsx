"use client";

/**
 * Live call view: the browser acts as the customer's phone.
 *
 * All websocket/audio work lives in lib/callClient.ts. This component only
 * turns CallClient events into React state (via a reducer) and renders them.
 */
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import * as Tabs from "@radix-ui/react-tabs";
import { useEffect, useReducer, useRef, useState, type FormEvent } from "react";
import { CallClient, type ConnState, type ServerEvent, type Stage } from "@/lib/callClient";
import { VOICE_HTTP_URL, VOICE_WS_URL } from "@/lib/config";
import { OUTCOME_LABEL, SEVERITY_BORDER, humanize, ms, time } from "@/lib/format";
import type { Outcome, Severity } from "@/lib/api";
import {
  Badge,
  Card,
  EmptyState,
  OutcomeBadge,
  PageHeader,
  SeverityBadge,
  TextLink,
  VerifiedBadge,
  buttonVariants,
  input,
} from "@/components/ui";
import { MicIcon, PhoneIcon, StatusDot } from "@/components/icons";
import { cn } from "@/lib/utils";

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

interface TranscriptItem {
  key: string;
  speaker: "agent" | "customer";
  text: string;
  turnId?: number;
  interrupted: boolean;
}

interface FeedItem {
  key: string;
  at: string;
  title: string;
  detail: string;
  severity: Severity;
}

interface CallState {
  callId: number | null;
  customer: string | null;
  campaign: string | null;
  stage: Stage | null;
  verified: boolean;
  recording: boolean | null;
  transcript: TranscriptItem[];
  tools: FeedItem[];
  compliance: FeedItem[];
  lastTtfa: number | null;
  outcome: { outcome: string; notes: string } | null;
  ended: boolean;
  blocked: { rule: string; reason: string } | null;
  errors: string[];
  policy: Record<string, unknown> | null;
}

const initialState: CallState = {
  callId: null,
  customer: null,
  campaign: null,
  stage: null,
  verified: false,
  recording: null,
  transcript: [],
  tools: [],
  compliance: [],
  lastTtfa: null,
  outcome: null,
  ended: false,
  blocked: null,
  errors: [],
  policy: null,
};

type Action = { kind: "event"; ev: ServerEvent } | { kind: "clientError"; message: string } | { kind: "reset" };

let seq = 0;
const nextKey = () => `k${++seq}`;
const nowIso = () => new Date().toISOString();

function reducer(state: CallState, action: Action): CallState {
  if (action.kind === "reset") return initialState;
  if (action.kind === "clientError") return { ...state, errors: [...state.errors, action.message] };

  const ev = action.ev;
  switch (ev.type) {
    case "call_started":
      return { ...state, callId: ev.call_id, customer: ev.customer, campaign: ev.campaign };
    case "blocked":
      return { ...state, blocked: { rule: ev.rule, reason: ev.reason } };
    case "error":
      return { ...state, errors: [...state.errors, ev.detail] };
    case "transcript":
      return {
        ...state,
        transcript: [
          ...state.transcript,
          { key: nextKey(), speaker: ev.speaker, text: ev.text, turnId: ev.turn_id, interrupted: false },
        ],
      };
    case "interrupted":
      // Mark the agent turn the customer talked over.
      return {
        ...state,
        transcript: state.transcript.map((t) =>
          t.speaker === "agent" && t.turnId === ev.turn_id ? { ...t, interrupted: true } : t,
        ),
      };
    case "state":
      return { ...state, stage: ev.stage, verified: ev.verified };
    case "tool":
      return {
        ...state,
        tools: [
          {
            key: nextKey(),
            at: nowIso(),
            title: ev.name,
            detail: JSON.stringify(ev.args),
            severity: "info" as Severity,
          },
          ...state.tools,
        ],
      };
    case "compliance":
      return {
        ...state,
        compliance: [
          { key: nextKey(), at: nowIso(), title: humanize(ev.kind), detail: ev.detail, severity: ev.severity },
          ...state.compliance,
        ],
      };
    case "policy":
      return { ...state, policy: ev.policy };
    case "outcome":
      return { ...state, outcome: { outcome: ev.outcome, notes: ev.notes } };
    case "latency":
      return { ...state, lastTtfa: ev.ttfa_ms };
    case "recording":
      return { ...state, recording: ev.enabled };
    case "ended":
      return {
        ...state,
        ended: true,
        stage: "ended",
        outcome: state.outcome ?? (ev.outcome ? { outcome: ev.outcome, notes: "" } : null),
      };
    case "interrupt":
      return state; // audio flush is handled inside CallClient
    default:
      return state;
  }
}

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

type InputMode = "mic" | "sim" | "type";

/** Suggested customer lines; the first is personalised with the callee's first name. */
const quickLines = (firstName: string) => [
  `Yes, this is ${firstName}.`,
  "March fourteenth, nineteen eighty four. My zip is one zero zero two seven.",
  "Yes please, text me the link.",
  "I'm driving, call me back tomorrow after 5pm.",
  "Stop calling me and put me on your do not call list.",
  "I want to speak to a real person.",
  "I don't want this call recorded.",
];

const STEPS: { stage: Stage; label: string }[] = [
  { stage: "greeting", label: "Greeting" },
  { stage: "verifying", label: "Verifying" },
  { stage: "verified", label: "Verified" },
  { stage: "ended", label: "Ended" },
];

// ---------------------------------------------------------------------------
// Small presentational pieces
// ---------------------------------------------------------------------------

function StageStepper({ stage, verified }: { stage: Stage | null; verified: boolean }) {
  const failed = stage === "verification_failed";
  // Treat "verification_failed" as reaching step 3 (shown red).
  const idx = stage == null ? -1 : failed ? 2 : STEPS.findIndex((s) => s.stage === stage);
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label="Call stage">
      {STEPS.map((s, i) => {
        const isFail = failed && i === 2;
        // "Verified" only counts as passed if verification actually succeeded
        // (a call can end straight from greeting, e.g. an opt-out).
        const done = i < idx && (i !== 2 || verified);
        const current = i === idx;
        const cls = isFail
          ? "bg-danger text-danger-foreground"
          : current
            ? "bg-primary text-primary-foreground"
            : done
              ? "bg-primary-soft text-primary-soft-foreground"
              : "bg-muted text-muted-foreground";
        return (
          <li key={s.stage} className="flex items-center gap-2" aria-current={current ? "step" : undefined}>
            <span className={`rounded-full px-3 py-1 text-xs font-medium ${cls}`}>
              {isFail ? "Verification failed" : s.label}
            </span>
            {i < STEPS.length - 1 && (
              <span aria-hidden className="text-subtle-foreground">
                →
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function CallStatePill({ conn, ended, elapsed }: { conn: ConnState; ended: boolean; elapsed: number }) {
  const live = conn === "open" && !ended;
  const label = live ? "Live" : conn === "connecting" ? "Connecting…" : conn === "idle" ? "Not started" : "Call ended";
  const cls = live
    ? "bg-success-soft text-success-soft-foreground ring-success/30"
    : conn === "connecting"
      ? "bg-info-soft text-info-soft-foreground ring-info/30"
      : "bg-muted text-muted-foreground ring-border";
  const mmss = `${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, "0")}`;
  return (
    <span
      className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-sm font-medium ring-1 ring-inset ${cls}`}
      role="status"
    >
      <span
        className={`h-2 w-2 rounded-full ${live ? "animate-pulse bg-success" : "bg-subtle-foreground"}`}
        aria-hidden
      />
      {label}
      {live && <span className="font-mono tabular-nums">{mmss}</span>}
    </span>
  );
}

/** Mic state at a glance: the ring grows with your voice level while the mic is on. */
function MicIndicator({ on, level, live }: { on: boolean; level: number; live: boolean }) {
  // RMS of speech is typically 0.01-0.3; scale so normal speech fills the ring.
  const scale = on ? 1 + Math.min(0.6, Math.sqrt(level) * 1.2) : 1;
  const label = !live ? "Mic off" : on ? "Mic on" : "Mic muted";
  return (
    <span className="inline-flex items-center gap-2 text-sm font-medium text-foreground" aria-label={label} role="img">
      <span className="relative grid h-9 w-9 place-items-center">
        <span
          className={`absolute inset-0 rounded-full transition-transform duration-75 ${on ? "bg-success/25" : "bg-muted"}`}
          style={{ transform: `scale(${scale})` }}
          aria-hidden
        />
        <span
          className={`relative grid h-9 w-9 place-items-center rounded-full ${
            on
              ? "bg-success text-card"
              : live
                ? "bg-warning-soft text-warning-soft-foreground"
                : "bg-muted text-muted-foreground"
          }`}
        >
          <MicIcon muted={!on} />
        </span>
      </span>
      <span aria-hidden>{label}</span>
    </span>
  );
}

function Feed({ items, empty }: { items: FeedItem[]; empty: string }) {
  if (items.length === 0) return <EmptyState>{empty}</EmptyState>;
  return (
    <ul className="max-h-72 space-y-2 overflow-y-auto pr-1">
      {items.map((it) => (
        <li key={it.key} className={`border-l-4 pl-3 ${SEVERITY_BORDER[it.severity]}`}>
          <div className="flex flex-wrap items-center gap-2 text-sm font-medium text-foreground">
            {it.title}
            {it.severity !== "info" && <SeverityBadge severity={it.severity} />}
            <span className="text-xs font-normal text-muted-foreground">{time(it.at)}</span>
          </div>
          {it.detail && <div className="font-mono text-xs break-words text-muted-foreground">{it.detail}</div>}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function LiveCall() {
  const { taskId } = useParams<{ taskId: string }>();
  const search = useSearchParams();
  const enforceHours = search.get("enforce_hours") !== "false";

  const [state, dispatch] = useReducer(reducer, initialState);
  const [conn, setConn] = useState<ConnState>("idle");
  const [micLevel, setMicLevel] = useState(0);
  const [micOn, setMicOn] = useState(false);
  const [agentSpeaking, setAgentSpeaking] = useState(false);
  const [simSending, setSimSending] = useState(false);
  const [mode, setMode] = useState<InputMode>("sim");
  const [simText, setSimText] = useState("");
  const [typed, setTyped] = useState("");

  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState<number | null>(null);

  const clientRef = useRef<CallClient | null>(null);
  const transcriptEnd = useRef<HTMLDivElement>(null);

  // Hang up and release mic/audio if the user navigates away mid-call.
  useEffect(() => () => clientRef.current?.dispose(), []);

  // Keep the newest transcript line in view.
  useEffect(() => {
    transcriptEnd.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [state.transcript.length]);

  async function startCall() {
    clientRef.current?.dispose();
    dispatch({ kind: "reset" });
    const client = new CallClient({
      taskId,
      enforceHours,
      voiceWsUrl: VOICE_WS_URL,
      voiceHttpUrl: VOICE_HTTP_URL,
      handlers: {
        onEvent: (ev) => dispatch({ kind: "event", ev }),
        onConnState: (s) => {
          setConn(s);
          if (s === "open") {
            setStartedAt(Date.now());
            setNow(Date.now());
          }
          if (s === "closed") setMicOn(false);
        },
        onMicLevel: setMicLevel,
        onAgentSpeaking: setAgentSpeaking,
        onSimSending: setSimSending,
        onError: (message) => dispatch({ kind: "clientError", message }),
      },
    });
    clientRef.current = client;
    try {
      await client.start(); // runs inside this click handler, so AudioContext may start
      if (mode === "mic") await toggleMic(true);
    } catch (e) {
      dispatch({ kind: "clientError", message: (e as Error).message });
    }
  }

  async function toggleMic(on: boolean) {
    const c = clientRef.current;
    if (!c) return;
    if (on) {
      try {
        await c.startMic();
        setMicOn(true);
      } catch {
        setMicOn(false);
      }
    } else {
      c.stopMic();
      setMicOn(false);
    }
  }

  function selectMode(m: InputMode) {
    setMode(m);
    // Only the mic mode keeps the microphone open.
    if (m !== "mic" && micOn) void toggleMic(false);
  }

  function sendSim(text: string) {
    if (!text.trim()) return;
    void clientRef.current?.sendSimulatedUtterance(text.trim());
  }

  function sendTyped(e: FormEvent) {
    e.preventDefault();
    if (!typed.trim()) return;
    clientRef.current?.sendText(typed.trim());
    setTyped("");
  }

  const live = conn === "open" && !state.ended;

  // Call timer: counts while the call is live.
  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [live]);
  const elapsed = startedAt && now ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0;
  const finished = state.ended || (conn === "closed" && state.callId !== null);

  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-3 text-sm">
        <TextLink href="/">← Dashboard</TextLink>
      </nav>
      <PageHeader
        title={state.customer ? `Call with ${state.customer}` : `Test call · task #${taskId}`}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            {state.campaign && <span>{humanize(state.campaign)}</span>}
            <Badge
              className={enforceHours ? undefined : "bg-warning-soft text-warning-soft-foreground ring-warning/30"}
            >
              Calling hours {enforceHours ? "enforced" : "not enforced (local test)"}
            </Badge>
          </span>
        }
      />

      {/* Call controls: always visible while the page scrolls. */}
      <section
        aria-label="Call controls"
        className="z-30 mb-6 rounded-lg border border-border bg-card/95 p-4 shadow-sm backdrop-blur sm:p-6 lg:sticky lg:top-16"
      >
        <div className="flex flex-wrap items-center gap-4">
          <CallStatePill conn={conn} ended={state.ended} elapsed={elapsed} />
          <MicIndicator on={micOn} level={micLevel} live={live} />
          <span
            className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium ${
              agentSpeaking ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground"
            }`}
            aria-live="polite"
          >
            <span
              className={`h-2 w-2 rounded-full ${agentSpeaking ? "animate-pulse bg-primary-foreground" : "bg-subtle-foreground"}`}
              aria-hidden
            />
            {agentSpeaking ? "Agent speaking" : "Agent listening"}
          </span>
          {simSending && <span className="text-xs text-success">Sending customer audio…</span>}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {live || conn === "connecting" ? (
              <>
                <button
                  type="button"
                  className={cn(
                    buttonVariants({ variant: "secondary" }),
                    mode === "mic" && !micOn && "ring-2 ring-warning/50",
                  )}
                  onClick={() => (mode === "mic" ? toggleMic(!micOn) : selectMode("mic"))}
                  disabled={!live}
                  aria-pressed={mode === "mic" ? !micOn : undefined}
                >
                  <MicIcon muted={!micOn} />
                  {mode !== "mic" ? "Use microphone" : micOn ? "Mute" : "Unmute"}
                </button>
                <button
                  type="button"
                  className={buttonVariants({ variant: "destructive" })}
                  onClick={() => clientRef.current?.hangup()}
                >
                  <PhoneIcon down />
                  End call
                </button>
              </>
            ) : (
              <button type="button" className={buttonVariants()} onClick={startCall}>
                <PhoneIcon />
                {conn === "idle" ? "Start call" : "Call again"}
              </button>
            )}
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
          <StageStepper stage={state.stage} verified={state.verified} />
          <div className="flex flex-wrap items-center gap-2">
            <VerifiedBadge verified={state.verified} />
            <Badge
              className={state.recording ? "bg-danger-soft text-danger-soft-foreground ring-danger/30" : undefined}
            >
              {state.recording === null ? (
                "Recording: not yet asked"
              ) : state.recording ? (
                <>
                  <StatusDot className="text-danger" /> Recording
                </>
              ) : (
                "Recording off"
              )}
            </Badge>
            <Badge title="Time from the end of your speech to the agent's first audio, last turn">
              Response time: {ms(state.lastTtfa)}
            </Badge>
          </div>
        </div>
      </section>

      {/* Gate refusal: the server checked DNC/hours/retries and said no. */}
      {state.blocked && (
        <div
          role="alert"
          className="mb-6 rounded-lg border border-danger/40 bg-danger-soft p-4 text-danger-soft-foreground"
        >
          <p className="font-semibold">This call was blocked before dialling: {humanize(state.blocked.rule)}</p>
          <p className="mt-1 text-sm">{state.blocked.reason}</p>
        </div>
      )}

      {state.errors.length > 0 && (
        <div
          role="alert"
          className="mb-6 rounded-lg border border-danger/40 bg-danger-soft p-4 text-sm text-danger-soft-foreground"
        >
          <p className="font-semibold">Something went wrong with the call</p>
          <ul className="mt-1 list-inside list-disc">
            {state.errors.map((e, i) => (
              <li key={i}>{e}</li>
            ))}
          </ul>
        </div>
      )}

      {finished && !state.blocked && (
        <div
          role="status"
          className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/30 bg-primary-soft p-4"
        >
          <div>
            <p className="flex items-center gap-2 font-semibold text-primary-soft-foreground">
              Call ended · <OutcomeBadge outcome={state.outcome?.outcome ?? "no_outcome"} />
            </p>
            {state.outcome?.notes && <p className="mt-1 text-sm text-primary-soft-foreground">{state.outcome.notes}</p>}
          </div>
          {state.callId != null && (
            <Link href={`/calls/${state.callId}`} className={buttonVariants()}>
              Review call →
            </Link>
          )}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3 [&>*]:min-w-0">
        {/* Left: transcript + input */}
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card title="Live transcript">
            <div
              className="max-h-[28rem] min-h-40 space-y-3 overflow-y-auto pr-1"
              aria-live="polite"
              aria-relevant="additions"
            >
              {state.transcript.length === 0 ? (
                <EmptyState title={live ? "Waiting for the agent…" : conn === "idle" ? "No call yet" : undefined}>
                  {live
                    ? "The agent opens with a short disclosure; it can't be interrupted."
                    : conn === "idle"
                      ? "Press Start call to connect this browser to the voice agent as the customer. Pick how you reply below: your microphone (use headphones), a synthesized customer voice, or typing."
                      : "The transcript appears here during the call."}
                </EmptyState>
              ) : (
                state.transcript.map((t) => (
                  <div key={t.key} className={`flex ${t.speaker === "customer" ? "justify-end" : "justify-start"}`}>
                    <div
                      className={`max-w-[85%] rounded-2xl px-4 py-2 text-sm ${
                        t.speaker === "agent"
                          ? "rounded-bl-sm bg-muted text-foreground"
                          : "rounded-br-sm bg-primary text-primary-foreground"
                      }`}
                    >
                      <div
                        className={`mb-0.5 text-[11px] font-semibold tracking-wide uppercase ${
                          t.speaker === "agent" ? "text-muted-foreground" : "text-primary-foreground/80"
                        }`}
                      >
                        {t.speaker === "agent" ? "Agent" : "You (customer)"}
                        {t.interrupted && (
                          <span className="ml-2 rounded bg-warning-soft px-1 text-warning-soft-foreground normal-case">
                            interrupted
                          </span>
                        )}
                      </div>
                      <span className={t.interrupted ? "opacity-70" : undefined}>{t.text}</span>
                    </div>
                  </div>
                ))
              )}
              <div ref={transcriptEnd} />
            </div>
          </Card>

          <Card title="Reply as the customer">
            <Tabs.Root value={mode} onValueChange={(v) => selectMode(v as InputMode)}>
              <Tabs.List
                aria-label="How you reply"
                className="mb-4 inline-flex flex-wrap rounded-md border border-border bg-muted p-1"
              >
                {(
                  [
                    ["mic", "Microphone"],
                    ["sim", "Simulated voice"],
                    ["type", "Type"],
                  ] as [InputMode, string][]
                ).map(([m, label]) => (
                  <Tabs.Trigger
                    key={m}
                    value={m}
                    className="rounded px-3 py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground data-[state=active]:bg-card data-[state=active]:text-foreground data-[state=active]:shadow-sm"
                  >
                    {label}
                  </Tabs.Trigger>
                ))}
              </Tabs.List>

              <Tabs.Content value="mic" className="space-y-3">
                <p className="text-sm text-muted-foreground">
                  Speak normally; the agent detects when you stop. Talk over the agent to test barge-in: its audio stops
                  at once. <strong className="text-foreground">Use headphones</strong>, or the agent hears itself.
                </p>
                <button
                  type="button"
                  className={micOn ? buttonVariants({ variant: "secondary" }) : buttonVariants()}
                  onClick={() => toggleMic(!micOn)}
                  disabled={!live}
                >
                  <MicIcon muted={micOn} />
                  {micOn ? "Mute microphone" : "Turn on microphone"}
                </button>
                {!live && <p className="text-xs text-muted-foreground">Start the call first.</p>}
              </Tabs.Content>

              <Tabs.Content value="sim" className="space-y-3">
                <p className="text-sm text-muted-foreground">
                  The voice server speaks your line in a second voice and streams it like microphone audio, so speech
                  recognition runs exactly as in a real call. No microphone needed.
                </p>
                <div className="flex flex-wrap gap-2">
                  {quickLines(state.customer?.split(" ")[0] ?? "Maria").map((l) => (
                    <button
                      key={l}
                      type="button"
                      className={cn(
                        buttonVariants({ variant: "secondary", size: "sm" }),
                        "h-auto min-h-control-sm py-1.5 text-left whitespace-normal",
                      )}
                      onClick={() => sendSim(l)}
                      disabled={!live || simSending}
                    >
                      {l}
                    </button>
                  ))}
                </div>
                <form
                  className="flex gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    sendSim(simText);
                    setSimText("");
                  }}
                >
                  <label htmlFor="simtext" className="sr-only">
                    Customer line to speak
                  </label>
                  <input
                    id="simtext"
                    className={input}
                    value={simText}
                    onChange={(e) => setSimText(e.target.value)}
                    placeholder={live ? "Something the customer says…" : "Start the call first"}
                    disabled={!live}
                  />
                  <button type="submit" className={buttonVariants()} disabled={!live || simSending || !simText.trim()}>
                    Speak
                  </button>
                </form>
              </Tabs.Content>

              <Tabs.Content value="type">
                <form className="flex gap-2" onSubmit={sendTyped}>
                  <label htmlFor="typed" className="sr-only">
                    Typed reply
                  </label>
                  <input
                    id="typed"
                    className={input}
                    value={typed}
                    onChange={(e) => setTyped(e.target.value)}
                    placeholder={
                      live ? "Type the customer's reply (skips speech recognition)…" : "Start the call first"
                    }
                    disabled={!live}
                  />
                  <button type="submit" className={buttonVariants()} disabled={!live || !typed.trim()}>
                    Send
                  </button>
                </form>
              </Tabs.Content>
            </Tabs.Root>
          </Card>
        </div>

        {/* Right: feeds */}
        <div className="min-w-0 space-y-6">
          <Card title="Compliance events">
            <Feed items={state.compliance} empty="Disclosures, verification and guardrail events show here." />
          </Card>
          <Card title="Tool calls">
            <Feed
              items={state.tools}
              empty="The agent's tool calls (verify, send link, schedule callback…) show here."
            />
          </Card>
          {state.policy && (
            <Card title="Policy shared after verification">
              <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-sm">
                {Object.entries(state.policy).map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="text-muted-foreground">{humanize(k)}</dt>
                    <dd className="break-words text-foreground">{String(v)}</dd>
                  </div>
                ))}
              </dl>
            </Card>
          )}
          {state.outcome && !finished && (
            <Card title="Outcome so far">
              <OutcomeBadge outcome={state.outcome.outcome} />
              <p className="mt-1 text-sm text-foreground">{OUTCOME_LABEL[state.outcome.outcome as Outcome] ?? ""}</p>
              {state.outcome.notes && <p className="mt-1 text-sm text-muted-foreground">{state.outcome.notes}</p>}
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
