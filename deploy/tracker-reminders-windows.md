# Windows scheduled reminder checks

This file is a setup guide, not an installed task. Use the approved application service account and protected environment settings. Confirm the Windows server timezone is India Standard Time, or translate the desired schedule explicitly.

Create a Windows Task Scheduler task with:

- Trigger: daily at the approved time (suggested 09:00 IST).
- Program: the deployed environment's absolute `.venv\Scripts\python.exe` path.
- Arguments: `manage.py tracker_reminders`.
- Start in: the absolute deployed application directory.
- Run whether the user is logged on or not, using the restricted application service identity.
- On overlapping runs: do not start a new instance.
- Record task completion/exit status in the server's approved operations monitoring.

Ensure the task receives the same database and protected SVNT environment settings as the web service. A task with the wrong data directory would check a different database. The no-argument command sends no email. Add `--deliver` only after explicit approval, SMTP configuration and a successful authorized internal test. Do not put credentials in task arguments.

Application-level database constraints also prevent duplicate notifications if a job is started twice. Investigate abandoned `sending` attempts using provider logs; do not automatically resend an uncertain attempt.
