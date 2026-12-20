"""Parse scheduled jobs and audit them for the failures a listing cannot show."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import List, Optional

CRON_LINE = re.compile(
    r"^\s*(?P<schedule>(?:[\d*/,\-]+\s+){4}[\d*/,\-]+)\s+(?P<command>.+)$"
)
ENV_LINE = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*=")
SHELL_BUILTINS = {"command", "exec", "test", "[", "cd", "if", "for", "while", "echo",
                  "printf", "set", "source", ".", "export", "true", "false", ":"}
OPERATORS = re.compile(r"&&|\|\||;|\||\$\(")
SPECIAL = {"@reboot", "@yearly", "@annually", "@monthly", "@weekly", "@daily", "@midnight", "@hourly"}


@dataclass
class Job:
    source: str                 # "crontab:user", "/etc/crontab", "timer:name.timer"
    schedule: str
    command: str
    user: Optional[str] = None
    line: Optional[int] = None
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    failed: bool = False


@dataclass
class Finding:
    code: str
    job: Job
    detail: str
    severity: str = "problem"   # problem | notice


def parse_crontab(text: str, source: str, default_user: Optional[str] = None,
                  has_user_field: bool = False) -> List[Job]:
    jobs: List[Job] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or ENV_LINE.match(line):
            continue
        if line.startswith("@"):
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            schedule, rest = parts[0], parts[1]
        else:
            match = CRON_LINE.match(line)
            if not match:
                continue
            schedule, rest = match.group("schedule"), match.group("command")
        user = default_user
        command = rest.strip()
        if has_user_field:
            bits = command.split(None, 1)
            if len(bits) != 2:
                continue
            user, command = bits[0], bits[1].strip()
        if not command or command.startswith("#"):
            continue
        jobs.append(Job(source=source, schedule=" ".join(schedule.split()), command=command,
                        user=user, line=number))
    return jobs


def parse_timers(payload: str) -> List[Job]:
    """systemctl list-timers --all --output=json"""
    try:
        data = json.loads(payload)
    except ValueError:
        return []
    jobs: List[Job] = []
    for entry in data if isinstance(data, list) else []:
        unit = entry.get("unit") or ""
        activates = entry.get("activates") or ""
        next_run = entry.get("next")
        last_run = entry.get("last")
        # `next` and `last` are strings on some systemd versions and integer
        # microsecond timestamps on others. The schedule column is only ever
        # compared and printed, so anything that is not text becomes "n/a"
        # rather than crashing the whole audit.
        schedule = next_run if isinstance(next_run, str) and next_run else "n/a"
        jobs.append(Job(
            source=f"timer:{unit}",
            schedule=schedule,
            command=activates if isinstance(activates, str) and activates else "(no unit)",
            next_run=next_run if isinstance(next_run, (str, int)) else None,
            last_run=last_run if isinstance(last_run, (str, int)) else None,
        ))
    return jobs


def command_path(command: str) -> Optional[str]:
    """First token of a simple command, or None when it is not checkable.

    Compound commands (&&, ||, ;, |, $(...)) and shell builtins are skipped rather
    than reported as missing binaries: guessing here produces false alarms.
    """
    text = command.strip()
    if OPERATORS.search(text):
        return None
    for prefix in ("/bin/sh -c ", "sh -c ", "bash -c ", "/bin/bash -c "):
        if text.startswith(prefix):
            rest = text[len(prefix):].strip()
            if len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in "\"'":
                rest = rest[1:-1]
            text = rest
            break
    try:
        first = text.split()[0]
    except IndexError:
        return None
    if first in SHELL_BUILTINS:
        return None
    return first


def resolve(binary: str) -> Optional[str]:
    if "/" in binary:
        return binary if os.path.exists(binary) else None
    return shutil.which(binary)


def normalise(schedule: str) -> str:
    # systemd's JSON reports some time fields as numbers, not strings, so a
    # schedule that reaches here may be an int even though the type says str.
    return " ".join(str(schedule).lower().split())


def audit(jobs: List[Job]) -> List[Finding]:
    findings: List[Finding] = []
    seen: dict = {}
    for job in jobs:
        binary = command_path(job.command)
        if binary:
            resolved = resolve(binary)
            if resolved is None:
                findings.append(Finding(
                    "missing-command", job,
                    f"the command {binary!r} does not exist on this machine",
                ))
        if job.failed:
            findings.append(Finding("failed-timer", job, "the unit is in a failed state"))
        if job.source.startswith("timer:") and not job.last_run and job.next_run:
            findings.append(Finding(
                "never-ran", job,
                "the timer has never run, and it is scheduled to run",
                severity="notice",
            ))
        key = (normalise(job.schedule), binary or job.command, job.user)
        if key in seen:
            findings.append(Finding(
                "duplicate", job,
                f"same schedule and command as {seen[key].source}"
                + (f" line {seen[key].line}" if seen[key].line else ""),
                severity="notice",
            ))
        else:
            seen[key] = job
    return findings


def read_crontabs() -> tuple:
    jobs: List[Job] = []
    notes: List[str] = []
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    if user:
        try:
            proc = subprocess.run(["crontab", "-l"], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, timeout=10)
            if proc.returncode == 0:
                jobs.extend(parse_crontab(proc.stdout, f"crontab:{user}", default_user=user))
            elif "no crontab" not in (proc.stderr or "").lower():
                notes.append(f"could not read the crontab for {user}: {proc.stderr.strip()}")
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            notes.append(f"could not run crontab: {exc}")
    if os.path.isfile("/etc/crontab"):
        try:
            with open("/etc/crontab", "r", encoding="utf-8", errors="replace") as fh:
                jobs.extend(parse_crontab(fh.read(), "/etc/crontab", has_user_field=True))
        except OSError as exc:
            notes.append(f"could not read /etc/crontab: {exc}")
    for directory in ("/etc/cron.d",):
        if os.path.isdir(directory):
            for entry in sorted(os.listdir(directory)):
                path = os.path.join(directory, entry)
                if not os.path.isfile(path):
                    continue
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        jobs.extend(parse_crontab(fh.read(), path, has_user_field=True))
                except OSError as exc:
                    notes.append(f"could not read {path}: {exc}")
    return jobs, notes


def read_timers() -> tuple:
    jobs: List[Job] = []
    notes: List[str] = []
    for scope in (["--system"], ["--user"]):
        try:
            proc = subprocess.run(
                ["systemctl", *scope, "list-timers", "--all", "--no-pager", "--output=json"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            notes.append(f"could not run systemctl {' '.join(scope)}: {exc}")
            continue
        if proc.returncode != 0:
            notes.append(f"systemctl {' '.join(scope)} list-timers failed: {(proc.stderr or '').strip()[:120]}")
            continue
        for job in parse_timers(proc.stdout):
            try:
                failed = subprocess.run(
                    ["systemctl", *scope, "is-failed", job.source.split("timer:", 1)[1]],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5,
                ).stdout.strip() == "failed"
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
                failed = False
            job.failed = failed
            jobs.append(job)
    return jobs, notes
