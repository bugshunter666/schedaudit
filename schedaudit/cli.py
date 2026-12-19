"""Command line entry point for schedaudit."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from . import __version__
from .audit import Finding, Job, audit, read_crontabs, read_timers

EXIT_CLEAN = 0
EXIT_PROBLEMS = 1
EXIT_USAGE = 3


class Parser(argparse.ArgumentParser):
    """Usage errors exit 3, not argparse's default 2, so each code means one thing."""

    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {message}", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)


def render(jobs: List[Job], findings: List[Finding], notes: List[str]) -> str:
    out = [f"schedaudit {__version__}"]
    sources = sorted({j.source.split(":")[0] if not j.source.startswith("timer:") else "timer"
                      for j in jobs})
    out.append(f"  {len(jobs)} jobs from {len(sources)} sources")
    out.append("")

    problems = [f for f in findings if f.severity == "problem"]
    notices = [f for f in findings if f.severity != "problem"]

    out.append("PROBLEMS" if problems else "PROBLEMS")
    if not problems:
        out.append("  none: every scheduled command still exists and no timer is failing")
    for f in problems:
        out.append(f"  ! {f.code}: {f.detail}")
        out.append(f"    {f.job.source}" + (f" line {f.job.line}" if f.job.line else ""))
        out.append(f"    schedule: {f.job.schedule}")
        out.append(f"    command:  {f.job.command}")
    out.append("")

    if notices:
        out.append("NOTICES")
        for f in notices:
            out.append(f"  * {f.code}: {f.detail}")
            out.append(f"    {f.job.source}" + (f" line {f.job.line}" if f.job.line else ""))
            out.append(f"    command:  {f.job.command}")
        out.append("")

    if notes:
        out.append("COULD NOT READ")
        for note in notes:
            out.append(f"  - {note}")
        out.append("")

    out.append("SUMMARY")
    out.append(f"  {len(jobs)} jobs checked, {len(problems)} problem(s), {len(notices)} notice(s)"
               + (f", {len(notes)} source(s) unreadable" if notes else ""))
    return "\n".join(out)


def as_json(jobs: List[Job], findings: List[Finding], notes: List[str]) -> dict:
    return {
        "tool": "schedaudit",
        "version": __version__,
        "jobs": [
            {"source": j.source, "schedule": j.schedule, "command": j.command,
             "user": j.user, "line": j.line, "last_run": j.last_run, "next_run": j.next_run,
             "failed": j.failed}
            for j in jobs
        ],
        "findings": [
            {"code": f.code, "severity": f.severity, "detail": f.detail,
             "source": f.job.source, "line": f.job.line, "command": f.job.command}
            for f in findings
        ],
        "unreadable": notes,
        "problems": len([f for f in findings if f.severity == "problem"]),
    }


def main(argv: Optional[List[str]] = None) -> int:
    p = Parser(
        prog="schedaudit",
        description="Audit the scheduled jobs on this machine: dead commands, failing timers, duplicates.",
        epilog="Examples:\n"
               "  schedaudit\n"
               "  schedaudit --json\n"
               "  schedaudit --timers-only",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--timers-only", action="store_true", help="skip crontabs")
    p.add_argument("--cron-only", action="store_true", help="skip systemd timers")
    p.add_argument("--json", action="store_true", help="machine readable output")
    p.add_argument("--version", action="version", version=f"schedaudit {__version__}")
    args = p.parse_args(argv)

    if args.timers_only and args.cron_only:
        print("schedaudit: --timers-only and --cron-only together leave nothing to check", file=sys.stderr)
        return EXIT_USAGE

    jobs: List[Job] = []
    notes: List[str] = []
    if not args.timers_only:
        cron_jobs, cron_notes = read_crontabs()
        jobs.extend(cron_jobs)
        notes.extend(cron_notes)
    if not args.cron_only:
        timer_jobs, timer_notes = read_timers()
        jobs.extend(timer_jobs)
        notes.extend(timer_notes)

    findings = audit(jobs)

    if args.json:
        print(json.dumps(as_json(jobs, findings, notes), indent=2, ensure_ascii=False))
    else:
        print(render(jobs, findings, notes))

    return EXIT_PROBLEMS if any(f.severity == "problem" for f in findings) else EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
