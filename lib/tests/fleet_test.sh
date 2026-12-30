#!/usr/bin/env bash
# fleet: jobs start, finish, report their real exit code, and can be collected.
#
# Everything runs against the `local` target with a private job directory and a
# private tmux server, so the suite needs no other machine and cannot see or
# disturb real jobs.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
source "$SCRIPT_DIR/assert.sh"
FLEET="$REPO_ROOT/skills/fleet/scripts/fleet"

if ! command -v tmux >/dev/null 2>&1; then
  echo "tmux is not installed; fleet cannot be tested here" >&2
  exit 1
fi

TMP="$(mktemp -d)"
export FLEET_HOME="$TMP/fleet" FLEET_CONF="$TMP/fleet.conf" FLEET_TMUX_SOCKET="fleet-test-$$"
printf '# test hosts\nhere local\n' > "$FLEET_CONF"
# Stand-in agents, first on PATH, and FLEET_KEEP_PATH so jobs use this PATH
# instead of the login shell's: the real CLIs are never run by this suite.
mkdir -p "$TMP/bin"
for a in claude codex copilot agy; do printf '#!/bin/sh\necho "stand-in %s"\ncat\n' "$a" > "$TMP/bin/$a"; chmod +x "$TMP/bin/$a"; done
export PATH="$TMP/bin:$PATH" FLEET_KEEP_PATH=1
mkdir -p "$TMP/work dir"
cleanup() { tmux -L "$FLEET_TMUX_SOCKET" kill-server 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT

echo "== a job runs and its output and exit code come back =="
"$FLEET" run here ok1 -- 'echo out-line; echo err-line >&2' >/dev/null; rc=$?
assert "run starts a job" "$rc"
"$FLEET" wait here ok1 --timeout 30 2>/dev/null; ok_rc=$?
"$FLEET" run here bad1 -- 'exit 7' >/dev/null
"$FLEET" wait here bad1 --timeout 30 2>/dev/null; bad_rc=$?
check "wait returns 0 for a job that succeeded" 0 "$ok_rc"
check "wait returns the job's own code for one that failed" 7 "$bad_rc"
out="$("$FLEET" out here ok1)"
check "out holds stdout and stderr" "out-line err-line" "$(echo $out)"

echo "== the working directory and the arguments arrive intact =="
"$FLEET" run here dir1 --dir "$TMP/work dir" -- pwd >/dev/null
"$FLEET" wait here dir1 --timeout 30 2>/dev/null
check "--dir is honored, spaces included" "$TMP/work dir" "$("$FLEET" out here dir1)"
"$FLEET" run here argv1 -- printf '%s|' 'two words' 'a$b' '' >/dev/null
"$FLEET" wait here argv1 --timeout 30 2>/dev/null
check "several arguments are passed exactly, not re-split or expanded" 'two words|a$b||' "$("$FLEET" out here argv1)"
"$FLEET" run here nodir1 --dir "$TMP/missing" -- true >/dev/null 2>&1; rc=$?
check "a missing directory is refused before anything starts" 5 "$rc"

echo "== status tells running from finished =="
"$FLEET" run here slow1 -- 'sleep 30' >/dev/null
st="$("$FLEET" status here)"
echo "$st" | grep -q "^here	slow1	running	"; running_rc=$?
echo "$st" | grep -q "^here	ok1	done:0	";  done_rc=$?
echo "$st" | grep -q "^here	bad1	running	"; control_rc=$?
check_control "status shows a live job as running" "$running_rc" "$control_rc"
assert "status shows a finished job with its code" "$done_rc"
echo "$st" | grep -q "^here	bad1	done:7	"; rc=$?
assert "status shows a failed job with its code" "$rc"

echo "== wait gives up on time, kill stops the job =="
"$FLEET" wait here slow1 --timeout 1 2>/dev/null; rc=$?
check "wait returns 124 when the job outlives the timeout" 124 "$rc"
"$FLEET" rm here slow1 >/dev/null 2>&1; rc=$?
check "rm refuses a running job" 8 "$rc"
"$FLEET" kill here slow1 >/dev/null
"$FLEET" wait here slow1 --timeout 10 2>/dev/null; rc=$?
check "a killed job reports 143" 143 "$rc"
"$FLEET" rm here slow1 >/dev/null; rc=$?
assert "rm forgets a finished job" "$rc"
"$FLEET" out here slow1 >/dev/null 2>&1; rc=$?
check "a forgotten job is gone" 6 "$rc"

echo "== a vanished job is reported, not waited on forever =="
"$FLEET" run here lost1 -- 'sleep 30' >/dev/null
tmux -L "$FLEET_TMUX_SOCKET" kill-session -t "=fleet-lost1"
"$FLEET" wait here lost1 --timeout 20 2>/dev/null; rc=$?
check "wait returns 98 when the session is gone with no exit code" 98 "$rc"

echo "== bad input is refused =="
"$FLEET" run here ok1 -- true >/dev/null 2>&1; rc=$?
check "a job name cannot be reused" 4 "$rc"
"$FLEET" run here 'Bad Name' -- true >/dev/null 2>&1; rc=$?
check "a job name with capitals or spaces is refused" 2 "$rc"
"$FLEET" run here '../x' -- true >/dev/null 2>&1; rc=$?
check "a job name cannot climb out of the job directory" 2 "$rc"
"$FLEET" run nowhere j1 -- true >/dev/null 2>&1; rc=$?
check "an unknown host is refused" 2 "$rc"
"$FLEET" run here j2 true >/dev/null 2>&1; rc=$?
check "a command without -- is refused" 2 "$rc"
[[ ! -e "$FLEET_HOME/jobs/j2" ]]; rc=$?
assert "a refused run leaves nothing behind" "$rc"

echo "== ask builds a read-only command for each agent =="
for agent in claude codex copilot agy; do
  line="$("$FLEET" ask here "$agent" t1 --dry-run)"; rc=$?
  assert "ask knows $agent" "$rc"
  echo "$line" | grep -q 'ticket.md'; rc=$?
  assert "  $agent is given the ticket file" "$rc"
done
check "claude runs in plan mode" 1 "$("$FLEET" ask here claude t1 --dry-run | grep -c -- '--permission-mode plan')"
check "codex runs in a read-only sandbox" 1 "$("$FLEET" ask here codex t1 --dry-run | grep -c -- '--sandbox read-only')"
check "agy runs in plan mode, sandboxed" 1 "$("$FLEET" ask here agy t1 --dry-run | grep -c -- '--mode plan --sandbox')"
# No agent may be handed a flag that switches its permission checks off.
loose=""
for agent in claude codex copilot agy; do
  "$FLEET" ask here "$agent" t1 --dry-run | grep -qE -- 'skip-permissions|allow-all|yolo|workspace-write|--mode auto|danger' && loose="$loose $agent"
done
check "no agent command switches permission checks off" "" "$loose"
echo 'claude -p --dangerously-skip-permissions' | grep -qE -- 'skip-permissions|allow-all|yolo|workspace-write|--mode auto|danger'; rc=$?
assert "  (control) that check does catch such a flag" "$rc"
check "--model is passed through" 1 "$("$FLEET" ask here claude t1 --model haiku --dry-run | grep -c -- '--model haiku')"
"$FLEET" ask here claude t1 --model 'x; rm -rf ~' --dry-run >/dev/null 2>&1; rc=$?
check "a model name with shell characters is refused" 2 "$rc"
"$FLEET" ask here nosuch t1 --dry-run >/dev/null 2>&1; rc=$?
check "an unknown agent is refused" 2 "$rc"
"$FLEET" ask here claude t1 --write --dry-run >/dev/null 2>&1; rc=$?
check "there is no --write mode" 2 "$rc"
printf '   \n' | "$FLEET" ask here claude t2 >/dev/null 2>&1; rc=$?
check "an empty ticket is refused" 2 "$rc"

echo "== a ticket reaches the job as a file, byte for byte =="
TICKET=$'Line one\n$HOME `id` "quoted"\nFLEET_EOF_1\nlast line'
printf '%s' "$TICKET" > "$TMP/ticket.md"
"$FLEET" ask here agy tk1 --ticket "$TMP/ticket.md" >/dev/null; rc=$?
assert "ask starts a job from a ticket file" "$rc"
"$FLEET" wait here tk1 --timeout 30 2>/dev/null
check "the stored ticket is the ticket, with nothing expanded" "$TICKET" "$(cat "$FLEET_HOME/jobs/tk1/ticket.md")"
check "the stand-in agent ran, not a real one, and was fed the ticket" "stand-in agy
$TICKET" "$("$FLEET" out here tk1)"

report_and_exit
