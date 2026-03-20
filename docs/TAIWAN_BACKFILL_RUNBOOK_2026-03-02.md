# Taiwan Backfill Runbook (2026-03-02)

## Scope

Document the Taiwan historical backfill workflow currently running in the background, including monitoring commands and service behavior.

## Current State (as of 2026-03-02)

- Backfill is running as a detached `systemd` transient unit:
  - Unit: `taiwan-backfill.service`
  - Command: `/opt/customs-trade-tracker/venv/bin/python /tmp/taiwan_backfill_detached.py`
- It resumes from existing `data/customs_taiwan.csv` content by:
  - Building monthly periods from `2014-01` through previous month
  - Marking a period complete only when all configured HS codes exist
  - Processing only missing periods

## Runtime Artifacts

- Primary progress log:
  - `/opt/customs-trade-tracker/data/taiwan_backfill_latest.log`
- Final summary file (written when run completes):
  - `/opt/customs-trade-tracker/data/taiwan_backfill_latest.out`

## Monitor Commands

```bash
systemctl status taiwan-backfill.service
journalctl -u taiwan-backfill -f
tail -f /opt/customs-trade-tracker/data/taiwan_backfill_latest.log
```

## Control Commands

```bash
# Stop current run
sudo systemctl stop taiwan-backfill.service

# Start a new transient run (same pattern used on 2026-03-02)
sudo systemd-run \
  --unit=taiwan-backfill \
  --property=WorkingDirectory=/opt/customs-trade-tracker \
  --property=User=ig88 \
  /opt/customs-trade-tracker/venv/bin/python /tmp/taiwan_backfill_detached.py
```

## Interaction With Korea Scheduler

- This backfill is independent from `customs-tracker.timer` and `customs-tracker.service`.
- Korea polling/email flow continues on its own schedule.
- Running both concurrently is supported; they share host resources but are separate systemd units.

## Persistence Note

- Current unit is transient (`/run/systemd/transient`).
- It survives terminal/Codex exit.
- It does not survive host reboot.
- For reboot persistence, create a permanent unit file under `/etc/systemd/system/` pointing to a repo-managed backfill script.
