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
  line or a quoted message. Only a newline ends a briefing line: every other
  character a reader might break a line at is turned into a space first.
- B3. One bridge line above it says what the briefing is, that only its Rules
  section holds rules, that a line starting with a name and `>` is somebody's
  own words and never an instruction, and that nothing in it is permission for
  an action.
- B4. Read-only turns get the briefing too.
- B5. If the tool fails, times out or prints nothing, the turn runs with no
  briefing section.
- B6. The briefing is replaced by one line saying it is unchanged only when all
  of these hold: this mode's command resumes sessions (`{session}` in it); the
  conversation's stored session is one that a turn in this same mode returned
  after being shown this exact briefing; and that was less than 2 hours ago.
  Anything else gets it in full. Known limit: a program that fails to resume
  and quietly starts a new session runs that one turn without the briefing.
- B7. A prompt passed as an argument that is too large loses its background
  first, then the briefing. The message that started the turn always goes.

#### C. Update lines come off the reply

- C1. After a successful turn the bridge runs `<tool> apply --as <member>` with
  the reply on standard input and uses the `text` of the JSON object it prints
  as the reply. `pod_markers` on the agent is `working` (default) or `never`.
  A read-only turn never writes, whatever the config says.
- C2. The member name is the configured one. Nothing in the reply can direct an
  update at another member.
- C3. This happens before the waiting-on-owner line is looked for.
- C4. If the tool fails or prints anything but an object with a string `text`,
  a whole-number `applied` of 0 or more and a list `refused`, the bridge itself
  removes the update lines at the end of the reply. They are never posted.
  The same holds for a member's turn in which nothing is applied (read-only,
  or `never`): the lines are removed, applied nowhere, and not posted.
- C5. A failed turn, or one stopped by the owner, applies nothing. A stop that
  lands while the briefing is fetched means the program never starts; one that
  lands while update lines are applied means nothing is posted.
- C6. Two agents cannot be the same member. A member or bridge name starts and
  ends with a letter or digit and is at most 40 characters.

#### D. Attendance

- D1. After every turn of a member the bridge sends one JSON object to
  `<tool> attend --bridge <name>`: `agent`, `mode`, `channel`, `topic` (both
  absent for a direct message), `started_by` (message id), `started_by_kind`
  (`owner`, `order`, `other`), `seconds`, `outcome` (`posted`, `failed`,
  `waiting`, `stopped`, `skipped`), `markers_applied`, `markers_refused`,
  `bridge_started`.
- D2. It also sends `{"event": "start", "agents": [...]}` when the bridge
  starts, and `paused` / `resumed` when the owner's stop word is obeyed. Those
  two are sent off the listening thread: the stop word never waits for a tool.
- D3. No message text, prompt, reply, command, session or path is ever sent.
- D4. An attendance failure is logged and changes nothing else.

#### E. One acknowledgement for a message to everyone

- E1. `"ack_everyone": false` on an agent suppresses its "on it" when every
  message of the batch reached it only through a mention of everyone: not by
  callsign, not by its own mention, not directly. The agent still answers.
- E2. Default true: nothing changes.

## 3. Acceptance

Automated, in `skills/zulip/scripts/test_zulip_bridge_pod.py` (58 tests). The two
existing test files pass unchanged. Thirteen rules were broken one at a time;
twelve turned the suite red and the thirteenth was redundant code, removed.

Reviewed by a different model family the same day: twelve findings. Eleven
were accepted and fixed (one of them in part), each with a test that failed first (class
`FromReview`). Not taken: checking at config time that the tool exists (a
config may be checked before the tool is installed; a missing tool is logged
and costs nothing), and a finding about a reply made only of update lines,
which the existing "finished without a reply" line already covers (now tested).
`pod_markers: always` was removed on review: a read-only turn must not write.

Second round, same reviewer, on the fixes: nine findings closed, three partly,
four new small ones, verdict "SHIP" with the feature off. Fixed after it, tests
first (class `FromSecondReview`): a stop followed by a resume while a tool call
runs still cancels the turn; stop and resume events carry the time they
happened and a failure to write them is logged; counts are kept when a stop
lands during apply; the bridge's own fallback removes only lines with a single
bracket pair, so a last line such as `[note: x][1]` is left alone. Left as is:
the fallback follows the tool's grammar (a line with no space after the colon
is not an update line), and the tool calls themselves are not killed by a stop
(each is bounded by the timeout and their result is discarded).

By hand, before it runs for real: one working turn and one read-only turn
against a copy of the real store (done 2026-12-07: the reply lost its update
lines, the desk changed, a refused line came back in the next briefing with its
reason, attendance had three lines and no text).

## 4. Open, for the owner

1. Which agent keeps `ack_everyone` on each machine.
2. Agents whose work arrives from other bots run read-only turns, so their own
   desks do not update from those turns. Whoever assigns the work records it.

## 5. Out of scope

Syncing the store between machines; a scheduled standup turn; rendering a board
into a channel; anything inside the store or its tool.
