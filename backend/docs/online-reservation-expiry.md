# Online payment reservation expiry

Run the Django management command from the backend directory:

```powershell
Set-Location "<project-root>\backend"
.\venv\Scripts\python.exe manage.py expire_online_reservations --batch-size 100
```

The command handles up to 100 due order groups per run by default. Schedule it
every minute in Windows Task Scheduler so an expired 15-minute reservation is
usually released within about a minute of its deadline. The command can be run
more than once; already resolved reservations are not released again.

## Windows Task Scheduler

Create a task with these settings:

- **Program/script:** `<project-root>\backend\venv\Scripts\python.exe`
- **Add arguments:** `manage.py expire_online_reservations --batch-size 100`
- **Start in:** `<project-root>\backend`
- **Trigger:** repeat every 1 minute, indefinitely.
- **Security option:** run under the service account that has the project's
  required database access and runtime configuration.

Use the actual absolute project path in each field. Configure task history or
the scheduler's normal exit-code monitoring to alert on a nonzero result. The
command returns a nonzero exit when an order needs manual reconciliation or
when an order failed processing; its summary reports processed, skipped,
failed, and reconciliation-required order counts. Output includes order IDs
for records requiring review, but no payment references or credentials.

## Production scheduling

Use the deployment platform's existing scheduler to invoke the same command
with the application's installed Python environment, database connectivity,
and runtime settings. A systemd timer, platform cron, or managed container
scheduled job can run it periodically. No Redis or Celery worker is required
for this command. Monitor nonzero exits and retain logs according to the
deployment's operational policy.
