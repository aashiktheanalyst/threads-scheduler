# Safe delayed-publisher recovery

The watchdog remains on its existing two-hour GitHub Actions schedule. In addition to
existing failure monitoring, it can now request a **new** recovery-only publishing
workflow when the most recent clean publisher run is at least 45 minutes old and
an untouched pending post is at least 30 minutes overdue, but not more than six
hours late. A verified preflight failure may also qualify. This does not modify
the posting schedule, add posts or replay a historical run.

## Guarded dispatch

The watchdog verifies the publisher is enabled, no publisher run is queued or
active, its last run is known clean (or known failed before publication), there is
no unresolved recent uncertain publishing attempt, and the durable journal is
verifiably empty. Missing or malformed state is not assumed clean. It excludes
failed, missed, already published, partial or otherwise ambiguous entries, and
does not start recovery while any incomplete/ambiguous pending publication exists.

Before dispatch it rereads the current schedule, journal, publisher run identity
(including attempt number and conclusion), and checks that no weekly optimizer
run is queued or active in the shared concurrency group. If state has changed, it
defers rather than displacing work. It saves a private attempt record before
dispatch, with a one-hour cooldown and a maximum of two attempts per unresolved
overdue episode. Unsafe or exhausted incidents still trigger attention.

The new workflow dispatch input `recovery_only: true` is passed only for watchdog
publishing recovery. Normal schedule/manual publication behavior is unchanged.
The same GitHub concurrency group serializes the new job with other publication
and weekly planning. At execution, the publisher rechecks current state (including
the journal and due window) and rechecks before each new post, using the existing
durable checkpoint and duplicate guards. If a candidate becomes too old, is no
longer pending, or was already published, the recovery job does not touch it.
A missing/uncertain journal or partial post stops recovery, not the safeguards.
Actual eligible publishing still updates publication status in the established way.

## Validation

`python recovery_selftest.py` uses synthetic scheduled records, mock remote run
metadata, an isolated temporary journal and mocked publishing/dispatch calls.
It never calls Threads, dispatches a real publisher or uses real credentials.
The full `python system_selftest.py` also runs this regression suite. A push to
main triggers the watchdog in audit-only mode and verifies dispatch permission
using the existing read-only probe; no production retries or live test posts.

Automatic recovery uses the existing standard public GitHub Actions runners,
existing permissions and existing repository token. No paid service, external
scheduler, account connection or new credential is required. It cannot guarantee
that GitHub schedules the watchdog on time or that external platform permissions
remain valid. If all scheduled triggers are delayed or an incident is uncertain,
the system may still need owner attention rather than risk a duplicate.
