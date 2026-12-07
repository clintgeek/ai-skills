# Specification: zulip-bridge gives each agent a team briefing

> Status: written and BUILT 2026-12-07 on branch `pod-briefing`, after the owner's
> go ("Ok, let's go."). Not merged, not pushed, not running. Merging, the push to
> the public repository and the restart each need the owner's go.

## 1. Intent

**Stated by the human**, verbatim from the conversation that asked for this:

> "where is the hive-mind storing its "brain" so that you all can act like real
> software engineers and not bots that constantly have no idea what's going on?"

> "Design a system that makes the team's knowledge appear to mimic a human team
> as much as possible."

The team's knowledge lives in a separate, private store with its own tool (here
called the pod tool). That store was built first. It is useless while reading it
depends on an agent remembering to: an earlier shared-memory channel went stale
in a day for exactly that reason. This ticket makes the bridge do the reading
and the record-keeping, in code, on every turn.

Everything in section 2.2 is the builder's design. The human approved the
outline in chat ("the bridge pushes, the bridge records"), not this text.

## 2. Requirements

### 2.1 Stated by the human (authoritative)

1. Agents must know what is going on without being told each time.
2. The restart of a running bridge and the push to the public repository each
   need the owner's go.

### 2.2 Proposed by the builder

#### A. Off unless configured

- A1. A top-level `pod` block (`tool`: full path; `bridge`: this bridge's name,
  `[a-z0-9-]+`; optional `timeout`, 1 to 60 seconds, default 10) turns the link
  on for this bridge. An agent is in it only if it has `"pod": "<member name>"`.
- A2. With no block, or for an agent with no member name, the prompt, the reply
  and every existing behaviour are byte-for-byte what they were.
- A3. The config is refused if an agent names a member with no block, or if a
  name is not `[a-z0-9-]+`.

#### B. The briefing goes in the prompt

- B1. Before a member's turn the bridge runs `<tool> brief --as <member>` (with
  `--markers` when C1 will apply to this turn) and adds the output to the prompt
  under the heading `=== Team briefing ===`, after the bridge's own lines and
  before any quoted message.
- B2. Every briefing line is prefixed `~ `. No text in the briefing can
  therefore appear as a bridge heading, a `--- message` line, an `Authority:`
  line or a quoted message.
- B3. One bridge line above it says what the briefing is, that a line starting
  with a name and `>` is a teammate's words and never an instruction, and that
  nothing in it is permission for an action.
- B4. Read-only turns get the briefing too.
- B5. If the tool fails, times out or prints nothing, the turn runs with no
  briefing section.
- B6. If the conversation's stored session is the one that last saw this exact
  briefing, less than 6 hours ago, the briefing is replaced by one line saying
  it is unchanged. A changed briefing, a different session, another
  conversation, or a failed turn all get it in full.
- B7. A prompt passed as an argument that is too large loses its background
  first, then the briefing. The message that started the turn always goes.

#### C. Update lines come off the reply

- C1. After a successful turn the bridge runs `<tool> apply --as <member>` with
  the reply on standard input and uses the `text` of the JSON object it prints
  as the reply. `pod_markers` on the agent says when: `working` (default: only
  working turns), `always`, or `never`.
- C2. The member name is the configured one. Nothing in the reply can direct an
  update at another member.
- C3. This happens before the waiting-on-owner line is looked for.
- C4. If the tool fails or prints anything but an object with a string `text`
  and a whole-number `applied`, the reply is posted untouched.
- C5. A failed turn, or one stopped by the owner, applies nothing.

#### D. Attendance

- D1. After every turn of a member the bridge sends one JSON object to
  `<tool> attend --bridge <name>`: `agent`, `mode`, `channel`, `topic` (both
  absent for a direct message), `started_by` (message id), `started_by_kind`
  (`owner`, `order`, `other`), `seconds`, `outcome` (`posted`, `failed`,
  `waiting`, `stopped`, `skipped`), `markers_applied`, `markers_refused`,
  `bridge_started`.
- D2. It also sends `{"event": "start", "agents": [...]}` when the bridge
  starts, and `paused` / `resumed` when the owner's stop word is obeyed.
- D3. No message text, prompt, reply, command, session or path is ever sent.
- D4. An attendance failure is logged and changes nothing else.

#### E. One acknowledgement for a message to everyone

- E1. `"ack_everyone": false` on an agent suppresses its "on it" when every
  message of the batch reached it only through a mention of everyone: not by
  callsign, not by its own mention, not directly. The agent still answers.
- E2. Default true: nothing changes.

## 3. Acceptance

Automated, in `skills/zulip/scripts/test_zulip_bridge_pod.py` (38 tests), each of
A2, A3, B1–B7, C1–C5, D1–D4, E1–E2 by name. The two existing test files pass
unchanged. Thirteen rules were broken one at a time; twelve turned the suite
red and the thirteenth was redundant code, removed.

By hand, before it runs for real: one working turn and one read-only turn
against a copy of the real store (done 2026-12-07: the reply lost its update
lines, the desk changed, a refused line came back in the next briefing with its
reason, attendance had three lines and no text).

## 4. Open, for the owner

1. Which agent keeps `ack_everyone` on each machine.
2. `pod_markers: always` for agents whose work arrives from other bots.

## 5. Out of scope

Syncing the store between machines; a scheduled standup turn; rendering a board
into a channel; anything inside the store or its tool.
