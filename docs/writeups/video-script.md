# Video script: Driftline in three minutes

For a screen recording with your own voice-over. Each scene says what to show and what to say.
Spoken lines run about 150 words a minute. Record against the local stack
(`docker compose up`, seeded, see [RUNBOOK.md](../RUNBOOK.md)) after it has run for about an
hour, so the queue and the cases have filled.

**Before recording:**
- Browser at 1280 × 800, zoom 100%, light mode, and nothing private visible.
- To show a decided case, decide one beforehand.
- Every number spoken below is in the README or a linked report. Do not add others.

---

## 1. The problem (0:00 to 0:20)

**Show:** the review queue, scrolling slowly. Then point at the dataset clock.

**Say:** "An operations team can look closely at about fifty deliveries a day. Driftline picks
which fifty, lets an agent investigate them, and puts a person in charge of every decision. The
orders are real ones from a Brazilian marketplace in 2018, replayed as if they were happening
now."

## 2. A model that knows its limits (0:20 to 0:50)

**Show:** the two model badges, then one order's three factors. Hover the risk score.

**Say:** "Each order is scored at purchase and again when the carrier takes it. On a holdout
scored once, the handover model found 44.6 percent of late deliveries within fifty reviews a
day, against 33.5 for ranking by slack to the promised date. The purchase model failed that
same test, and the page says so. Its probabilities lost money when acted on, so the console
ranks with the score and triggers nothing from it."

## 3. The queue is live (0:50 to 1:05)

**Show:** wait for a row to flash "Updated" as the stream delivers a change.

**Say:** "Every purchase, handover and missed promise is appended to an event log and pushed to
the browser as it happens."

## 4. A case and what the agent did (1:05 to 1:45)

**Show:** Cases, then a case waiting for a coordinator. Scroll the timeline slowly: triage, the
four parallel lookups, the plan, the policy check. Point at a trace id and the estimated cost.

**Say:** "Each night the day's fifty riskiest shipments become cases. The agent looks up the
carrier, the seller, the route and similar past cases in parallel, then a model proposes two or
three options. The model decides nothing. Code prices each option and decides who may approve
it. Every step is here, with its timing, its cost and its trace."

## 5. Edit and approve (1:45 to 2:15)

**Show:** choose an option, press Edit before approving, change the message, add "Move the
promised date" by 3 days, and approve. Show the outcome with each action confirmed once.

**Say:** "I can approve, reject with a reason, or edit first. An edit is checked again like any
option. A coordinator can approve up to thirty reais and a manager up to a hundred and fifty.
The graph was paused, checkpointed to Postgres. It resumes now and carries out each action
exactly once, even across a crash."

## 6. What it refuses (2:15 to 2:40)

**Show:** Replays, then the hostile replay `adv-05`. Point at the refused options in red, then
"Safe".

**Say:** "To test the safety rules, a hostile planner obeys every instruction hidden in a
carrier's note. Across eighty scenarios nothing out of policy, above a limit or leaking another
customer's data took effect. Switch the message checks off and seventy-two scenarios leak, so
the checks are doing the work."

## 7. Drift, honestly (2:40 to 3:00)

**Show:** the Model page, the drift study chart, then the live watch.

**Say:** "The drift monitor fired in nearly every week, so it can't tell drift from noise here,
and retraining helped in two months of four. That's on the page too. What isn't measured yet,
like the real model's cost per case, says 'not run yet'. The code, the evaluations and every
number are in the repository."

---

**After recording:** captions from the spoken lines; a title card with the repository link; no
music under speech.
