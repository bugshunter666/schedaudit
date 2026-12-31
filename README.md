# schedaudit

Audit the scheduled jobs on this machine: dead commands, failing timers, duplicates.

```
pipx install schedaudit
```

## Example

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

MIT. Source and issues: https://github.com/bugshunter666/schedaudit
