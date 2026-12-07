# Specification: zulip-bridge knows who is waiting on the owner

> Status: written 2026-12-06; the bridge half (section 2.2 A-D, F) was BUILT the
> same day on branch `bridge-waiting-signal` after the owner's go ("Let's go and
> do what we can"). The open questions in section 4 were built as recommended
> and are still the owner's to change. Not merged, not pushed, not running.

## 1. Intent

The owner wants a small always-on screen (an old phone running a browser board)
that shows when an agent is waiting on them, so a "need your go" does not sit
unseen in a Zulip topic while they are in meetings. The screen is fed by the
desk-display service on the owner's workstation, which already serves boards
and a status API.

Today nothing can feed it. The bridge knows which agent has a turn running or
queued, but not whether a posted reply is waiting on the owner, and it exposes
no API: only a state file and a log.

**Stated by the human**, verbatim from the conversation that asked for this:

> "I'm kinda torn between dedicated music player and agent pager"

> "Could hammerspoon know when agents are waiting? Or api from the bridge?"

> "Go ahead and spec it but don't build yet"

> "Maybe a scrolling ticker on the tablet surfacing agent needs?"

That last quote moves the likely first reader from the phone to a strip on the
existing desk tablet board. It changes nothing in the bridge half: the status
in section D and the contract in section E serve either screen.

Everything below section 2.1 is the builder's proposed answer to the second
quote. The human has seen it only as a four-step outline in chat. Treat it as a
proposal awaiting approval, not as requirements the human wrote.

## 2. Requirements

### 2.1 Stated by the human (authoritative)

1. Something the desk-display service can read must say when agents are
   waiting on the owner.
2. The source may be the bridge (an API) or the desk-display service itself.
3. Specify only. Do not build until the owner approves.

### 2.2 Proposed by the builder (awaiting approval)

This spec covers the **bridge half** in full and the **contract** the
desk-display service consumes. The board itself, the music player and the
desk-display service's code are out of scope (section 5).

#### A. The agent declares it

- A1. When the feature is on (section D), the prompt the bridge builds for an
  owner-started turn, or a turn started by a valid passed-on order, tells the
  agent: if it cannot continue without the owner's decision, end the reply
  with a last line of exactly `[waiting-on-owner: <the question, one line>]`.
  The prompt also says not to use it for a courtesy question.
- A2. The marker counts only as the **last non-empty line** of the reply. A
  marker anywhere else (mid-reply, in a quote or code block) is not honored
  and is posted as ordinary text. Bold or italics round the marker are
  forgiven; backticks are not, because that is quoting it. *(Added while
  building.)*
- A3. An honored marker line is removed before the reply is posted. If nothing
  else is left, the question text is posted as the reply.
- A4. Read-only turns (started by anyone who is not the owner) never record a
  wait, and their prompt does not mention the marker. A marker in such a reply
  is still removed, so it never shows in Zulip. Reason: otherwise any bot or
  person could put text of their choosing on the owner's screen.
- A5. Fallback for a forgotten marker: in a turn where a marker would have been
  honored, if the last non-empty line of the reply ends with `?`, a wait is
  recorded with kind `question`. A declared marker records kind `declared`.
  The reply is posted unchanged.

#### B. What is recorded

- B1. At most one wait per agent per conversation (channel + topic, or the
  direct-message thread). A newer wait in the same conversation replaces the
  older one.
- B2. A wait holds: agent name, where (channel and topic, or "direct"), the id
  of the posted message, the time it was posted, the kind, and the question
  as one line of plain text, clipped to 140 characters, with line breaks and
  control characters removed.
- B3. A wait is recorded only after the reply has been posted and Zulip has
  returned its message id. A reply that failed to post, a failed turn, and a
  turn cut off by `hive stop` record nothing.
- B4. Waits live in the bridge's state file and survive a restart.

#### C. What clears it

- C1. Any message from the owner (checked by numeric id, as everywhere else in
  the bridge) in the same conversation, with a higher message id than the
  wait's, clears it. This happens whether or not the message is addressed to
  that agent or starts a turn, and while the agent is paused.
- C2. Owner messages found while catching up after a restart also clear,
  however old they are. Clearing is safe to do late; starting a turn is not.
- C3. No model clears a wait, and a wait does not expire. The age is in the
  status so a reader can show it.
- C4. `hive stop` clears waits only by rule C1 (it is an owner message in one
  topic). Waits elsewhere stay.

#### D. The status endpoint

- D1. Off unless the config has a top-level `status` block (`bind`, `port`,
  and `token_file` when required). With no block the bridge behaves exactly as
  it does today: no listener, no marker text in prompts, no waits recorded.
- D2. `GET /status` returns one JSON object: a shape version (1; *added on the
  reader's request*), a generation time, and for each
  agent on this bridge its display name, whether it is paused, turns running,
  turns queued, and its waits (B2). Every other path or method gets 404 or 405.
  The endpoint is read-only; nothing it receives changes any state.
- D3. If `bind` is not a loopback address, a bearer token is required, read
  from `token_file`, which must be mode 600. The config check refuses a
  non-loopback bind without one, and refuses a token shorter than 16
  characters *(added while building)*. The comparison is constant-time. A missing or
  wrong token gets 401 with no body detail.
- D4. The response never contains message bodies, prompts, command lines,
  session ids, file paths, credentials or quota figures: only what D2 lists.
- D5. The listener runs on its own thread. A slow, stalled or malformed client
  cannot delay a turn, the stop word or a drain, and an error in the listener
  is logged and never takes the bridge down. If the port cannot be bound the
  bridge logs it and keeps running without the endpoint.
- D6. Python standard library only, as the rest of the bridge.

#### E. Contract for the reader (desk-display service; not built here)

- E1. One bridge runs per machine. The reader polls each and merges them.
- E2. A bridge that cannot be reached, or whose answer is older than the
  reader's poll allows, is shown as **unknown**, never as "nobody waiting".
  A pager that reads green when it is blind is worse than no pager.
- E3. The question text is model output. The reader must render it as plain
  text, never as HTML or markdown.
- E4. The phone holds no Zulip login and never talks to a bridge directly.

#### F. Documentation

- F1. `skills/zulip/SKILL.md` section 8 gains a bullet describing the marker,
  the clearing rule and the endpoint.
- F2. `skills/zulip/bridge.example.json` gains a `status` block with an
  `_status` note, and `skills/zulip/status.example.json` shows the answer's
  shape for whoever builds a reader; a test keeps it in step with the code. No real host, port or token appears in the repo; deployment
  values belong in each machine's private config.

#### G. Changes after review (2026-12-07)

A cross-model scan of the first build found two defects, both fixed with tests:

- G1. A last line that was a quote, or sat in a code block, could borrow an
  earlier line's question or marker and be recorded as a wait. The last line
  is now judged itself.
- G2. An IPv6 bind passed the config check and then could not be served.

Also from that scan: every verb but GET is refused the same way (token first,
then 405); a closing question that the length limit cut out of the posted
reply is not recorded; a token file that is not text is a config problem
rather than a crash. Known and left: connections to the endpoint are not
capped, so it belongs on loopback or a trusted network only.

## 3. Acceptance tests

Added to `scripts/test_zulip_bridge.py` / `test_zulip_bridge_rules.py`. Each
one is confirmed red against the code without the change before it counts.

1. Owner-started turn, reply ends with the marker: the marker is not in the
   posted text; a `declared` wait exists with the posted message's id.
2. The same reply in a read-only turn: marker removed, no wait.
3. Marker in the middle of a reply, or inside a code block: posted as is, no
   wait.
4. Reply whose last line ends in `?`, no marker: posted unchanged, `question`
   wait recorded. Same reply in a read-only turn: no wait.
5. Posting fails: no wait. Turn fails: no wait. Stopped mid-turn: no wait.
6. Owner posts in the same topic, not addressed to the agent: wait cleared,
   no turn started. Owner posts in a different topic: wait stays. Someone who
   is not the owner posts in the same topic: wait stays.
7. Owner message with a lower id than the wait's: wait stays.
8. Restart: the wait is still there. A catch-up owner message older than the
   catch-up limit clears it and starts no turn.
9. A second wait in the same conversation replaces the first; waits in two
   topics are both listed.
10. Question text with newlines, control characters and 500 characters comes
    out as one clean line of at most 140.
11. No `status` block: no listener, prompt unchanged from today, marker not
    stripped, nothing recorded.
12. `GET /status` on loopback returns the fields in D2 and nothing in D4.
    Other paths 404, `POST` 405.
13. Non-loopback bind with no `token_file`: config refused. With one: no
    token 401, wrong token 401, right token 200. A token file readable by
    others: config refused.
14. A client that connects and sends nothing does not delay a turn or a
    `hive stop`.
15. Port already in use: the bridge starts, logs it, and runs turns.

## 4. Open questions for the owner

1. **Question-mark fallback (A5).** Keep it in the first version? Recommended:
   yes, as the softer `question` kind, so the board can show it differently
   from a declared wait. Cost: an agent that ends on a rhetorical question
   lights the pager.
2. **Question text on the screen (B2).** The phone sits where others can see
   it. Show the one-line question, or only the agent and topic? Recommended:
   send it in the status and let the board decide.
3. **Read-only turns (A4).** An agent reviewing for another agent may
   genuinely need the owner. Recommended: not in the first version.
4. **No expiry (C3).** A wait stays until the owner posts in that topic.
   Recommended as written; the alternative is a board that quietly forgets a
   real question.
5. **Dismissing without replying.** Under C1 the only way to clear a wait is
   to post in the topic. An emoji reaction would be lighter, but the bridge
   listens for messages only, so that is a second change. Recommended: later.

## 5. Out of scope

- The phone board, its layout, and the music player.
- The desk-display service's code and its merged API (only the contract, E).
- Reactions, push notifications, sounds.
- Any write or control action over HTTP. The endpoint only reports.
- A "last turn failed" or quota view. The bridge already posts both in Zulip.
