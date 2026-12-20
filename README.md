# schedaudit

[![test](https://github.com/bugshunter666/schedaudit/actions/workflows/test.yml/badge.svg)](https://github.com/bugshunter666/schedaudit/actions/workflows/test.yml)

Audit the scheduled jobs on this machine: dead commands, failing timers, duplicates.

If you were searching for it: **which cron jobs on this server are broken**, or **find cron
jobs pointing at scripts that no longer exist**.

```
pipx install git+https://github.com/bugshunter666/schedaudit
```

There is no PyPI package. The repository and its release are the only source; the name is
unclaimed on PyPI, not ours.

```
$ schedaudit
schedaudit 0.2.2
  4 jobs from 2 sources

PROBLEMS
  none: every scheduled command still exists and no timer is failing

COULD NOT READ
  - could not run crontab: [Errno 13] Permission denied: 'crontab'
  - systemctl --system list-timers failed: System has not been booted with systemd as init system (PID 1). Can't operate.
Failed to connect to bus: Host is down
  - systemctl --user list-timers failed: Failed to connect to bus: $DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not defined (consider using --machine=<user>@.h

SUMMARY
  4 jobs checked, 0 problem(s), 0 notice(s), 3 source(s) unreadable
```

That is a real run in a container with no systemd and no permission to read a crontab. It found
no problem in the files it could read, and it named the three sources it could not read instead
of reporting a clean machine.

When a job does point at something that is gone, the same command prints this. Reproduce it
with a stub `crontab` on `PATH`, which is how the tests feed it a fixed crontab:

```
mkdir -p /tmp/stub
printf '#!/bin/sh\nprintf "0 2 * * * /usr/local/bin/backup.sh --full\\n"\n' > /tmp/stub/crontab
chmod +x /tmp/stub/crontab
PATH=/tmp/stub:$PATH schedaudit --cron-only
```

```
schedaudit 0.2.2
  5 jobs from 3 sources

PROBLEMS
  ! missing-command: the command '/usr/local/bin/backup.sh' does not exist on this machine
    crontab:sandbox line 1
    schedule: 0 2 * * *
    command:  /usr/local/bin/backup.sh --full

SUMMARY
  5 jobs checked, 1 problem(s), 0 notice(s)
```

The job count in that second run includes the `/etc/crontab` and `/etc/cron.d` entries on the
machine, so your totals will differ; the finding will not.

## Why this exists

A listing tells you what is scheduled. It does not tell you that the script a job points at
was removed in the last upgrade, that a timer has been failing every night since March, or
that the same job runs twice from two files. Those failures are silent: cron mails a bounce
that nobody reads, and a failed timer just sits there.

`schedaudit` reads every cron source it can see and every systemd timer, then answers one
question per job: would this still work if it fired now?

## What it checks

- **missing-command**: the first token of the command no longer exists, resolved the way a
  shell would (`PATH` lookup for bare names, direct check for paths).
- **failed-timer**: `systemctl is-failed` reports the timer's unit as failed.
- **never-ran**: a timer is scheduled but has never run.
- **duplicate**: the same schedule and command appear in two places.

Sources read: your own crontab, `/etc/crontab`, `/etc/cron.d/*`, and `systemctl list-timers`
for the system and user managers. Anything it could not read is printed under COULD NOT READ,
so silence is never mistaken for a clean bill.

## Use it

```
schedaudit
schedaudit --json
schedaudit --cron-only
schedaudit --timers-only
```

Exit codes: `0` nothing found, `1` at least one problem, `3` usage error.

Code 2 is not used by this tool. A usage error exits 3, because the parser's default of 2
would otherwise be indistinguishable from a real result.

## Limits, honestly

- Compound commands (`a && b`, `a | b`, `a; b`, `$(...)`) are not checked for existence,
  because the first token is often a shell builtin and guessing produces false alarms. A dead
  binary inside a compound command will not be reported.
- It checks that the command exists, not that it works. A script that exists and fails is
  invisible here.
- `systemctl` output is parsed from `list-timers --output=json`, which needs systemd 246 or
  newer. On older systems the timers are reported as unreadable rather than empty.
- Other users' crontabs are only visible if you can read them; run as root to audit the whole
  machine. Otherwise the tool says it could not read them.
- `/etc/cron.{hourly,daily,weekly,monthly}` directories are not scanned in this version.
- Nothing is changed or disabled. This is a report.

## Development

```
git clone https://github.com/bugshunter666/schedaudit
cd schedaudit
python3 -m unittest discover -s tests
```

The tests use stub `crontab` and `systemctl` binaries and fixture JSON, so they need neither
systemd nor root.

## License

MIT
