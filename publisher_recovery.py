"""Fail-closed eligibility rules for fresh, never-started publishing recovery."""
from datetime import datetime, timedelta

MIN_LATE_MINUTES = 30
STALE_MINUTES = 45
MAX_LATE_HOURS = 6
COOLDOWN_HOURS = 1

def time_value(value):
    try:
        t=datetime.fromisoformat(value.replace("Z","+00:00"))
        return t if t.tzinfo is not None else None
    except (AttributeError,TypeError,ValueError): return None

def eligible_pending(entry, now, max_late_hours=MAX_LATE_HOURS):
    if not isinstance(entry,dict) or entry.get("status")!="pending" or not isinstance(entry.get("id"),str) or not entry["id"]:
        return False
    # No ambiguous state, even if the current journal is empty.
    if any(entry.get(key) for key in ("published_ids","cta_id","published_at","cta_used","last_error")):
        return False
    due=time_value(entry.get("publish_at"))
    if due is None: return False
    return timedelta(minutes=MIN_LATE_MINUTES)<=now-due<=timedelta(hours=min(MAX_LATE_HOURS,max_late_hours))

def recovery_candidates(schedule,journal,now,max_late_hours=MAX_LATE_HOURS):
    if not isinstance(journal,dict): return "journal_unverified",[]
    if journal: return "uncertain_checkpoint",[]
    if not isinstance(schedule,dict) or not isinstance(schedule.get("threads"),list):
        return "schedule_unverified",[]
    threads=schedule["threads"]
    if any(not isinstance(x,dict) or not isinstance(x.get("id"),str) or not x["id"] or time_value(x.get("publish_at")) is None for x in threads):
        return "schedule_unverified",[]
    if len({x["id"] for x in threads})!=len(threads): return "duplicate_schedule_ids",[]
    # Don't start another post when a previous multi-part post is incomplete.
    if any(x.get("status")=="partial" or (x.get("status")=="pending" and any(x.get(k) for k in
           ("published_ids","cta_id","published_at","cta_used","last_error"))) for x in threads):
        return "incomplete_or_uncertain_post",[]
    candidates=sorted((x for x in threads if eligible_pending(x,now,max_late_hours)),key=lambda x:time_value(x["publish_at"]))
    return ("eligible",candidates) if candidates else ("no_eligible_overdue_posts",[])

def dispatch_guard(workflow,runs,expected_id,latest_safe,historical_uncertain,schedule,journal,now):
    if workflow.get("state")!="active": return "workflow_not_active",[]
    if not isinstance(runs,list) or not runs or any(not isinstance(r,dict) for r in runs):
        return "runs_unverified",[]
    if any(r.get("status")!="completed" for r in runs): return "publisher_active_or_queued",[]
    if any(time_value(r.get("created_at")) is None for r in runs): return "runs_unverified",[]
    latest=max(runs,key=lambda r:time_value(r["created_at"]))
    if latest.get("id")!=expected_id: return "publisher_run_changed",[]
    if not latest_safe or historical_uncertain: return "uncertain_run",[]
    return recovery_candidates(schedule,journal,now)
