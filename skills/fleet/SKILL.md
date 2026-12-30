---
name: fleet
description: Run long, heavy or messy jobs on the other machines over SSH, and hand a written ticket to another vendor's agent CLI for a read-only second opinion. Use when work would tie up or overload the machine the user is typing on, when something should keep running after the session ends, when a build or test run is needed on the machine that hosts the real services, or when a review from a different model family is wanted. No daemon and nothing to install on the target except tmux.
---

# fleet

`~/.ai/skills/fleet/scripts/fleet` starts a job on another machine and lets you
collect it later. A job is a tmux session on the target plus a small directory
there (`~/.fleet/jobs/<job>`) with its command, its log and its exit code. If
this session ends, the job carries on.

Read `~/.ai/local/FLEET.md` first if it exists. It says which machines there
are, what each is for, and what you may do on them without asking.

## The loop

```bash
fleet hosts                                   # who is up, what is installed where
fleet run box build1 --dir ~/src/app -- 'make test && make lint'
fleet wait box build1 --timeout 900           # exits with the job's own code
fleet tail box build1 80                      # or: fleet out box build1
fleet rm box build1                           # when you have what you need
```

- **Name jobs for what they are** (`api-tests`, `img-build-2`). Lowercase
  letters, digits, `-` and `_`. A name cannot be reused until you `rm` it.
- **One argument after `--` is a shell line**, so `&&`, pipes and `$VARS` work
  and are evaluated on the target. Several arguments are one command, passed
  exactly as given.
- **`wait` is how you learn the result.** It returns the job's exit code, 124
  if it is still running at the timeout, and 98 if the job vanished (the
  machine rebooted). On 124, do something else and come back; do not poll in a
  tight loop.
- **Start independent jobs together**, on different machines when they are
  heavy, then wait on each. `fleet status` shows all of them.
- **Getting code there is git's job.** `fleet` moves no files. Push a branch
  and have the job check it out, or work in a directory the target already has.

## A second opinion from another vendor

```bash
fleet ask zephy codex review1 --dir ~/src/app --ticket /path/to/ticket.md
fleet wait zephy review1 --timeout 900
fleet out zephy review1
```

`ask` gives the ticket to an agent CLI (`claude`, `codex`, `copilot`, `agy`) in
that CLI's own read-only mode. The agent can read the directory and answer; it
cannot edit files or run commands that change anything. `--dry-run` prints the
exact command line without running it. `--model` picks a model by that CLI's
own name for it.

Write the ticket for a reader who starts cold: what to look at, what question
to answer, what form the answer should take. For a full adversarial review of a
change against its spec, use the `ai-battle` skill instead; it adds the
framing, the spec check and the scorecard.

There is deliberately no mode that lets a remote agent edit and run things
unattended. Doing that means switching the agent's permission checks off, and
that is the user's decision to make, not something to add quietly.

## Keeping the machines in step

`fleet sync` pulls `~/.ai` on every host and prints where each one ended up. A
host with uncommitted changes is reported and left alone.

## Setting up a machine

Copy `skills/fleet/fleet.conf.example` to `~/.ai/local/fleet.conf` and list the
hosts as seen from that machine: a name, then an SSH destination or the word
`local`. Write a `~/.ai/local/FLEET.md` beside it describing them. Both are
ignored by git, because hostnames and access notes differ per machine and do
not belong in a public repo.

## When it goes wrong

- **`unknown host`**: the name is not in `local/fleet.conf`.
- **Exit 98 from `wait`**: the tmux session is gone and left no exit code. The
  log up to that point is still in `fleet out`.
- **A command "not found" on the target that works when you SSH in**: the job
  borrows the PATH of the target's interactive login shell. If the tool is set
  up somewhere else, give its full path.
