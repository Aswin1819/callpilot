# Customer brief: CallPilot

**Customer persona.** Dana, Director of Customer Operations at a regional property and casualty
carrier (or a large independent agency) with roughly 150k policies. Her team of 12 service reps
spends most of its outbound time on three call types: renewal reminders, chasing missing claim
documents, and premium-due reminders. She reports to the COO on retention and claim cycle time,
and to Compliance on every outbound call.

**Pain.**
* Reps reach only part of the renewal list before renewal dates; uncontacted customers lapse or
  shop around. Retention is the KPI the business watches most.
* Claims stall for days waiting for a repair estimate or photos. Every day open costs adjuster time
  and customer goodwill.
* Outbound calling is repetitive and compliance-heavy (disclosures, identity checks, DNC, calling
  hours). Mistakes are expensive: TCPA statutory damages are $500 per call, up to $1,500 if wilful,
  and class actions multiply that.
* Off-the-shelf voice bots are black boxes. Compliance will not sign off on what it cannot audit.

**What CallPilot does.** Works the outbound queue for the three call types. The agent discloses that
it is an AI and that the call may be recorded, verifies identity (date of birth + ZIP) before saying
anything about the account, explains the reason for the call, and ends with exactly one outcome:
renewed/resolved, callback scheduled, wants a human, wrong person, or do-not-call. Every call
leaves a redacted transcript, an outcome, a compliance event trail and an independent audit result.

**Success metrics (pilot, 6 weeks, one call type).**
| Metric | Target | Where it is measured |
|---|---|---|
| Compliance violations on audited calls | **0** (hard gate) | post-call audit, eval gate in CI |
| Renewal-list coverage before renewal date | +30 pts vs. baseline | campaign dashboard |
| Outcome correctly classified (vs. human QA sample) | >= 95% | call review + QA sampling |
| Calls needing a human (wants_human) | tracked, not minimised | escalations in compliance log |
| Time to first agent audio (p50 / p95) | < 1.2 s / < 2 s with streaming cloud STT/TTS | call metrics |
| Cost per completed contact | < 25% of rep cost | billing + outcomes |

Today's measured baseline on a laptop CPU with local engines: see `evals/report.md` (latency there is
well above target; the gap is speech-to-text on CPU, and closing it is mostly a provider choice).

**Scope cuts (on purpose, for the pilot).**
* No real dialing. The Twilio adapter is built and tested but cannot place calls (DECISIONS.md D7).
* No payments, document uploads or coverage changes on the call. The agent sends a secure link;
  money and documents move through the carrier's existing portal.
* English only; one voice; no voicemail drops (the agent hangs up on machines).
* No inbound calls, no SMS conversations, no CRM write-back connector (records live in CallPilot's DB
  and are exposed by API).
* Identity check is DOB + ZIP. A production rollout should match the carrier's existing phone
  verification policy (some require the policy number or a one-time code).

**Risks and how the design answers them.** *Not legal advice; a carrier's counsel must review.*
* **TCPA consent.** The FCC confirmed in February 2024 that AI-generated voices count as "artificial
  or prerecorded voice" under the TCPA. Calls to cell phones need prior express consent; marketing
  calls need prior express *written* consent. Renewal and claim calls to existing customers are
  usually informational, but a renewal call that drifts into upselling may become telemarketing.
  CallPilot only dials customers already in the book, keeps the script informational, and has no
  upsell tool. Consent records must come from the carrier's systems before any real dialing.
* **Revoking consent / DNC.** Customers can revoke consent "by any reasonable means"; FCC rules
  require honouring it promptly (within 10 business days under the 2024 rules). CallPilot honours
  it instantly: the number goes on the internal DNC list mid-call and every future attempt is blocked
  by the pre-call gate. The National DNC Registry must also be scrubbed for any telemarketing.
* **Calling hours.** Federal: 8 am-9 pm callee local time. Some states are stricter (Florida's
  FTSA: 8 am-8 pm and at most 3 calls per 24 h on the same subject). Default window is 9 am-8 pm in
  the customer's timezone, with retry limits; both are configurable per state.
* **Call recording.** About a dozen states (e.g. California, Florida, Illinois, Washington,
  Pennsylvania) require all-party consent. The agent gives a recording notice in its first sentence,
  stops and discards the recording if the customer objects, and the audit checks that it did.
* **AI disclosure.** Several states require bots to disclose themselves in some contexts (e.g.
  California's bot disclosure law). CallPilot discloses in the first sentence, cannot be interrupted
  during it, and never claims to be human (audit rule R10).
* **Privacy (GLBA, state privacy laws).** No account detail before verification; information gating
  is structural (the model has no account data until verification succeeds). Transcripts and logs
  are redacted before storage. Two failed verifications lock the call into callback/human only.
* **Model risk.** LLM mistakes are contained by code: hard-rule detectors run before the model,
  tools are gated by call stage, an output guard runs after it, and an independent audit runs after
  the call. Eval gate in CI: zero violations on the persona set, including prompt-injection and
  social-engineering personas.
* **Customer experience.** Barge-in is supported, a human is always one sentence away, and calls
  are short by design (turn limit, then a callback).
