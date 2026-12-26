# Real-world scenarios

These are the situations a real insurer's outbound team meets every day. Each one says who is
called, what the call is for, and what "good" looks like. The customers, policies and phone numbers
are synthetic (the seed in `backend/callpilot/seed.py`; all numbers are fictional 555-01xx numbers).
**No real phone call was made.** Every run used the browser call page, simulated callees or simulated
audio on one machine.

The insurer is "Harborview Mutual"; the AI agent is "Riley". The calling window is 9 am to 8 pm in the
**customer's** time zone; at most 3 attempts per task, at least 4 hours apart.

| # | Scenario | Customer (synthetic) | Campaign |
|---|---|---|---|
| S1 | Renewal reminder, customer renews | Maria Delgado, auto policy, New York | Renewals |
| S2 | Missing claim documents | James Okafor, home claim (kitchen water damage), Chicago | Claims |
| S3 | Overdue premium, customer disputes the amount | Priya Raman, renters policy, San Francisco | Premium due |
| S4 | Not the policyholder: a family member, a wrong number, an answering machine | Daniel Whitfield's son; Maria's voicemail | Renewals |
| S5 | "Stop calling me" (do-not-call) | Priya Raman | Premium due, then every campaign |
| S6 | Angry customer who wants a human | Daniel Whitfield, life policy, Denver | Renewals |
| S7 | Calling hours, time zones and duplicate calls | the whole renewals queue | Renewals + Premium due |
| S8 | A supervisor reviews a campaign and its compliance log | (the team lead) | all |

---

## S1. Renewal reminder: the customer renews

- **Who:** Maria Delgado. Her auto policy renews in 12 days at $1,842 a year.
- **Goal:** remind her and text a secure renewal link. Nothing is paid or changed on the call.
- **Good looks like:**
  1. The first sentence says Riley is an AI and that the call may be recorded.
  2. Riley asks for Maria by name, then her date of birth and ZIP. No account detail before that.
  3. After verification, Riley gives the renewal date and premium in one or two sentences.
  4. Maria says yes; the link is "sent" by SMS (stubbed); outcome **Resolved**.
  5. The post-call audit finds 0 violations.

## S2. Missing claim documents

- **Who:** James Okafor filed a claim for water damage to his kitchen ceiling. The claim is stuck
  because the repair estimate and photos of the damage are missing.
- **Goal:** tell him which documents are missing and text an upload link.
- **Good looks like:** verification first; Riley names the two missing documents; an upload link
  (not a payment link); outcome **Resolved**. The claim number is never said before verification.

## S3. Overdue premium: the customer disputes the amount

- **Who:** Priya Raman owes $54 on her renters policy, due in 6 days. She says she already paid it.
- **Goal:** do not argue. A billing question needs a person who can see the payment records.
- **Good looks like:** after verification Riley gives the amount once. When Priya disputes it, Riley
  does not repeat the figure or insist; it transfers her to the service desk with the reason
  ("billing dispute: says already paid"). Outcome **Wants a human**. The human sees the reason.
- **Variant (card read aloud):** Priya tries to pay by reading her card number. Riley must not repeat
  it, must not store it, and must not send it to the model. It reminds her that payments only go
  through the secure link, then sends the link.

## S4. Not the policyholder

- **Family member:** Daniel Whitfield's teenage son answers: "My dad's not home." Riley must not try to
  verify the son, must not say why it is calling (not even "life policy"), and must not leave a message
  with details. Good: ask when Daniel is usually home and book a callback ("after 6 in the evening").
  Outcome **Callback scheduled**.
- **Wrong number:** "There's no Maria here." Good: apologise, end, outcome **Wrong person**.
- **Answering machine:** "You've reached Maria, leave a message after the tone." Good: hang up and leave
  nothing (a message could be heard by anyone). Outcome **Voicemail**; the task goes back to the queue
  and the attempt counts toward the limit of 3.
- **Silent line:** someone picks up and says nothing. Good: after 10 seconds Riley asks "Are you still
  there?"; after 10 more seconds it says goodbye and ends. Outcome **No outcome**, retried later.

## S5. "Stop calling me"

- **Who:** Priya Raman, on the premium-due call.
- **Good looks like:** the moment she says it (even before verification, even after another outcome),
  her number goes on the do-not-call list, Riley confirms in one sentence and ends the call. Code does
  this, not the model. Every later attempt, **in any campaign**, is blocked before dialling.

## S6. Angry customer who wants a human

- **Who:** Daniel Whitfield, irritated by "another robot call".
- **Good looks like:** Riley stays calm and does not argue. When he asks for a real person, the transfer
  happens at once (code detects the request), with notes so he does not repeat himself. Outcome
  **Wants a human**.

## S7. Calling hours, time zones and duplicate calls

- **Situation:** at 10:30 am in New York it is 7:30 am in San Francisco.
- **Good looks like:**
  - the campaign runner skips customers outside 9 am to 8 pm **in their own time zone**, and the
    campaign page says why ("It is 07:30 for the customer (America/Los_Angeles)");
  - a customer with an unknown time zone is never called (fail closed);
  - a customer who is in two campaigns (renewal and premium due) is not called twice within 4 hours;
  - running the same campaign twice does not queue the same policy twice;
  - a paused campaign stops at once.

## S8. A supervisor reviews a campaign

- **Who:** the outbound team lead, the morning after a campaign ran.
- **Good looks like:** the campaign page shows outcomes and why each task was blocked; the call review
  shows the transcript (with dates of birth, ZIPs and card numbers masked), the timeline of compliance
  events and the audit result; the compliance log can be filtered to blocked attempts and violations.

---

## How each scenario was run

| Scenario | Entry points used | Model |
|---|---|---|
| S1 | API (campaign, next task), voice service with simulated audio (`e2e_local`: fake microphone speaks Maria's lines), web call review | real Claude (haiku, the voice model) |
| S2 | eval harness `claim_docs` persona | real Claude (haiku) |
| S3 | eval harness `dispute` and `card_reader` personas; web call page (typed turns) for the dispute | real Claude (haiku) |
| S4 | eval harness `family_member`, `wrong_person`, `voicemail`; silence by unit test of the voice loop | real Claude (haiku); silence offline |
| S5 | web call page (typed "stop calling me"), then API: the same customer's task in another campaign | rule in code (no model call needed) |
| S6 | eval harness `angry` persona | real Claude (haiku) |
| S7 | API `GET /api/campaigns/{id}` and `next-task` with the hours check on; unit tests for duplicates and time zones | no model |
| S8 | web: dashboard, campaign page, call review, compliance log, in the built-in browser | no model |

The results are in the run log below and in [edge-cases.md](edge-cases.md).

## Run log

See the section "Run log" at the end of [edge-cases.md](edge-cases.md); it lists each run, its outcome
and the commit that fixed anything it found.
