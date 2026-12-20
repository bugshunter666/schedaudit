import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from schedaudit.audit import Job, audit, command_path, parse_crontab, parse_timers, resolve
from schedaudit.cli import main


class ParseTests(unittest.TestCase):
    def test_user_crontab(self):
        text = "MAILTO=a@b\n# comment\n*/5 * * * * /usr/bin/true\n@daily /usr/bin/true --flag\n"
        jobs = parse_crontab(text, "crontab:me", default_user="me")
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].schedule, "*/5 * * * *")
        self.assertEqual(jobs[0].command, "/usr/bin/true")
        self.assertEqual(jobs[0].user, "me")
        self.assertEqual(jobs[1].schedule, "@daily")

    def test_system_crontab_has_user_field(self):
        text = "0 2 * * * root /usr/bin/true\n"
        jobs = parse_crontab(text, "/etc/crontab", has_user_field=True)
        self.assertEqual(jobs[0].user, "root")
        self.assertEqual(jobs[0].command, "/usr/bin/true")

    def test_comments_and_blank_lines_are_skipped(self):
        self.assertEqual(parse_crontab("\n# x\n\n", "s"), [])

    def test_timers_with_numeric_timestamps(self):
        """systemd 249+ reports next/last as integer microseconds.

        A timer with a numeric timestamp used to reach the duplicate check as an
        int and crash on .lower(), which only shows up on a machine where
        systemd is actually running. The parse has to survive it.
        """
        payload = json.dumps([
            {"unit": "backup.timer", "activates": "/usr/bin/true",
             "next": 1700000000000000, "last": 1699990000000000},
        ])
        jobs = parse_timers(payload)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].schedule, "n/a")
        self.assertEqual(jobs[0].command, "/usr/bin/true")
        # The audit is where the crash used to happen.
        self.assertEqual(audit(jobs), [])

    def test_timers_from_json(self):
        payload = json.dumps([
            {"unit": "backup.timer", "activates": "backup.service",
             "next": "Mon 2026-12-21 02:00:00 EET", "last": "Sun 2026-12-20 02:00:00 EET"},
            {"unit": "poll.timer", "activates": "poll.service",
             "next": "Mon 2026-12-21 00:00:00 EET", "last": None},
        ])
        jobs = parse_timers(payload)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].source, "timer:backup.timer")
        self.assertIsNone(jobs[1].last_run)

    def test_bad_json_is_ignored(self):
        self.assertEqual(parse_timers("not json"), [])


class CommandTests(unittest.TestCase):
    def test_simple_command(self):
        self.assertEqual(command_path("/usr/bin/true --x"), "/usr/bin/true")

    def test_shell_wrapper_is_unwrapped(self):
        self.assertEqual(command_path("/bin/sh -c '/usr/bin/true --x'"), "/usr/bin/true")

    def test_cd_prefix_is_ignored(self):
        self.assertIsNone(command_path("cd /srv && ./run.sh"))

    def test_resolve_absolute_and_path(self):
        self.assertEqual(resolve("/bin/sh"), "/bin/sh")
        self.assertIsNone(resolve("/nonexistent/binary"))
        self.assertIsNotNone(resolve("sh"))


class AuditTests(unittest.TestCase):
    def job(self, command="/usr/bin/true", schedule="0 2 * * *", source="crontab:me", **kw):
        return Job(source=source, schedule=schedule, command=command, **kw)

    def test_healthy_job_has_no_findings(self):
        self.assertEqual(audit([self.job()]), [])

    def test_missing_command_is_a_problem(self):
        findings = audit([self.job(command="/usr/local/bin/gone.sh --now")])
        self.assertEqual(findings[0].code, "missing-command")
        self.assertEqual(findings[0].severity, "problem")

    def test_failed_timer(self):
        findings = audit([self.job(source="timer:backup.timer", failed=True)])
        self.assertEqual([f.code for f in findings], ["failed-timer"])

    def test_never_run_timer_is_a_notice(self):
        findings = audit([self.job(source="timer:x.timer", next_run="Mon", last_run=None)])
        self.assertEqual(findings[0].code, "never-ran")
        self.assertEqual(findings[0].severity, "notice")

    def test_duplicate_schedule_and_command(self):
        findings = audit([self.job(user="me"), self.job(source="crontab:other", user="me")])
        self.assertEqual(findings[0].code, "duplicate")

    def test_different_schedule_is_not_duplicate(self):
        self.assertEqual(audit([self.job(), self.job(schedule="0 3 * * *")]), [])


class CliTests(unittest.TestCase):
    def run_cli(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_json_shape(self):
        code, out = self.run_cli(["--json"])
        payload = json.loads(out)
        self.assertEqual(payload["tool"], "schedaudit")
        self.assertIn("jobs", payload)
        self.assertIn("findings", payload)
        self.assertIn(code, (0, 1))

    def test_render_has_sections(self):
        code, out = self.run_cli([])
        self.assertIn("PROBLEMS", out)
        self.assertIn("SUMMARY", out)

    def test_both_filters_is_usage_error(self):
        code, _ = self.run_cli(["--timers-only", "--cron-only"])
        self.assertEqual(code, 3)

    def test_missing_command_through_a_stub_crontab(self):
        with tempfile.TemporaryDirectory() as tmp:
            stub = os.path.join(tmp, "crontab")
            with open(stub, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\necho '0 2 * * * /usr/local/bin/gone.sh'\n")
            os.chmod(stub, os.stat(stub).st_mode | stat.S_IEXEC)
            with mock.patch.dict(os.environ, {"PATH": tmp + ":/usr/bin:/bin", "USER": "me"}):
                code, out = self.run_cli(["--cron-only", "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(payload["findings"][0]["code"], "missing-command")


class ExitCodeTests(unittest.TestCase):
    def test_bad_flag_exits_three(self):
        import contextlib
        import io
        with self.assertRaises(SystemExit) as caught:
            with contextlib.redirect_stderr(io.StringIO()):
                main(["--nonsense-flag"])
        self.assertEqual(caught.exception.code, 3)


if __name__ == "__main__":
    unittest.main()


class CommandUnwrapping(unittest.TestCase):
    """`sh -c "..."` is unwrapped, and an empty quoted command stays uncheckable.

    Mutation testing found the length guard on the unwrap unguarded: the suite
    checked a quoted command with content, never the two-character case where
    stripping the quotes leaves nothing to run.
    """

    def test_a_quoted_command_is_unwrapped(self):
        self.assertEqual(command_path('sh -c "/usr/bin/env"'), "/usr/bin/env")
        self.assertEqual(command_path('bash -c "ls"'), "ls")

    def test_an_empty_quoted_command_is_not_checkable(self):
        self.assertIsNone(command_path('sh -c ""'))
        self.assertIsNone(command_path("bash -c ''"))

    def test_a_single_quote_character_is_not_a_pair(self):
        self.assertEqual(command_path('sh -c "'), '"')

    def test_compound_commands_are_skipped(self):
        for command in ("a && b", "a || b", "a; b", "a | b", "echo $(date)"):
            self.assertIsNone(command_path(command), command)


class TimerFailure(unittest.TestCase):
    def test_a_timer_whose_unit_is_failed_is_marked(self):
        from schedaudit import audit as audit_module

        payload = json.dumps([{
            "unit": "backup.timer", "activates": "backup.service",
            "next": "n/a", "last": "Sun 2026-12-20 09:00:00 EET", "passed": "",
        }])

        class Result:
            def __init__(self, stdout="", returncode=0, stderr=""):
                self.stdout, self.returncode, self.stderr = stdout, returncode, stderr

        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            if "list-timers" in argv:
                return Result(stdout=payload)
            return Result(stdout="failed\n")

        with mock.patch.object(audit_module.subprocess, "run", fake_run):
            jobs, notes = audit_module.read_timers()
        timers = [j for j in jobs if j.source.startswith("timer:")]
        self.assertEqual(len(timers), 2)   # one scope for the system, one for the user
        self.assertTrue(all(j.failed for j in timers))

    def test_a_timer_that_is_not_failed_is_not_marked(self):
        from schedaudit import audit as audit_module

        payload = json.dumps([{
            "unit": "backup.timer", "activates": "backup.service",
            "next": "n/a", "last": "Sun 2026-12-20 09:00:00 EET", "passed": "",
        }])

        class Result:
            def __init__(self, stdout="", returncode=0, stderr=""):
                self.stdout, self.returncode, self.stderr = stdout, returncode, stderr

        def fake_run(argv, **kwargs):
            if "list-timers" in argv:
                return Result(stdout=payload)
            return Result(stdout="active\n")

        with mock.patch.object(audit_module.subprocess, "run", fake_run):
            jobs, notes = audit_module.read_timers()
        timers = [j for j in jobs if j.source.startswith("timer:")]
        self.assertEqual(len(timers), 2)
        self.assertFalse(any(j.failed for j in timers))


class RenderSections(unittest.TestCase):
    def _job(self):
        return Job(source="crontab:root", schedule="0 3 * * *", command="/bin/true", line=4)

    def test_a_problem_is_listed_under_problems(self):
        from schedaudit.audit import Finding
        from schedaudit.cli import render
        job = self._job()
        out = render([job], [Finding(code="missing-binary", job=job, detail="gone")], [])
        self.assertIn("missing-binary", out)
        self.assertNotIn("none: every scheduled command still exists", out)

    def test_no_problems_says_so(self):
        from schedaudit.cli import render
        out = render([self._job()], [], [])
        self.assertIn("none: every scheduled command still exists", out)

    def test_a_notice_is_not_counted_as_a_problem(self):
        from schedaudit.audit import Finding
        from schedaudit.cli import render, as_json
        job = self._job()
        notice = Finding(code="duplicate", job=job, detail="runs twice", severity="notice")
        out = render([job], [notice], [])
        self.assertIn("none: every scheduled command still exists", out)
        self.assertIn("runs twice", out)   # the notice itself is still shown
        self.assertEqual(as_json([job], [notice], [])["problems"], 0)

    def test_the_json_problem_count_counts_only_problems(self):
        from schedaudit.audit import Finding
        from schedaudit.cli import as_json
        job = self._job()
        findings = [
            Finding(code="a", job=job, detail="x"),
            Finding(code="b", job=job, detail="y"),
            Finding(code="c", job=job, detail="z", severity="notice"),
        ]
        self.assertEqual(as_json([job], findings, [])["problems"], 2)
