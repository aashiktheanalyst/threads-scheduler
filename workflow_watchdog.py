"""Bounded recovery watchdog. A publisher at an uncertain state is never replayed."""
import os, json, base64
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import publisher_recovery as recovery

SRC = "aashiktheanalyst/threads-scheduler"
DST = "aashiktheanalyst/threads-sales-analytics"
NOW = datetime.now(timezone.utc)
START = datetime(2026,12,24,8,56,tzinfo=timezone.utc)
CFG = {
    "publish.yml": (4, 2, {"recovery_only":"true"}),
    "token-health.yml": (32, 2, {"renew_now":"false","verify_rotator":"false"}),
    "threads-analytics.yml": (32, 2, {}),
    "weekly-optimizer.yml": (192, 2, {"dry_run":"false"}),
    "replenish-content.yml": (120, 2, {"force":"false"}),
    "maintenance.yml": (32, 2, {"dry_run":"false"}),
}
FAIL = {"failure","startup_failure","timed_out","action_required"}
def ts(s): return datetime.fromisoformat(s.replace("Z","+00:00"))
def api(repo,path,token,method="GET",body=None,missing=False,raw=False):
    req = Request("https://api.github.com/repos/"+repo+path,method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization":"Bearer "+token,"User-Agent":"threads-watchdog",
        "Accept":"application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "Content-Type":"application/json","X-GitHub-Api-Version":"2022-11-28"})
    try:
        with urlopen(req,timeout=25) as r:
            b=r.read()
            return json.loads(b) if b else {}
    except HTTPError as e:
        if missing and e.code==404: return None
        raise RuntimeError("GitHub request failed (HTTP %d)"%e.code) from None
    except Exception:
        raise RuntimeError("GitHub connection or response failed") from None
def read(path,token):
    x=api(DST,"/contents/"+path,token,missing=True)
    return (json.loads(base64.b64decode(x["content"])),x["sha"]) if x else ({},None)
def save(path,token,report,sha):
    b={"message":"Update private workflow health","content":base64.b64encode(
        (json.dumps(report,indent=2,sort_keys=True)+"\n").encode()).decode()}
    if sha: b["sha"]=sha
    return api(DST,"/contents/"+path,token,"PUT",b)["content"]["sha"]
def safety(jobs):
    steps=[s for j in jobs for s in j.get("steps",[])]
    p=[s for s in steps if s.get("name")=="Publish what is due"]
    s=[s for s in steps if s.get("name")=="Save state"]
    if len(p)!=1: return "uncertain"
    if p[0].get("conclusion")=="skipped" and any(
       x.get("conclusion")=="failure" and any(y in x.get("name","").lower() for y in ("checkout","setup-python")) for x in steps):
        return "preflight"
    if p[0].get("conclusion") in ("success","failure") and len(s)==1 and s[0].get("conclusion")=="success":
        return "saved"
    return "uncertain"
def action(reason,attempts=0,last=None):
    if reason in ("disabled","action_required","uncertain","publisher_stale","publisher_recovery_blocked","stuck","overdue"):
        return "attention"
    cooldown=recovery.COOLDOWN_HOURS if reason=="publisher_recovery_due" else 3
    if last and NOW-ts(last)<timedelta(hours=cooldown): return "wait"
    return "attention" if attempts>=2 else "retry"
def test():
    assert action("failure")=="retry"
    assert action("failure",2)=="attention"
    assert action("failure",1,NOW.isoformat())=="wait"
    assert action("uncertain")=="attention"
    assert action("overdue")=="attention"
    assert action("publisher_recovery_due")=="retry"
    assert action("publisher_recovery_due",1,NOW.isoformat())=="wait"
    assert action("publisher_recovery_due",2)=="attention"
    assert safety([])=="uncertain"
    assert safety([{"steps":[{"name":"Run actions/checkout@v4","conclusion":"failure"},{"name":"Publish what is due","conclusion":"skipped"}]}])=="preflight"
    assert safety([{"steps":[{"name":"Publish what is due","conclusion":"success"},{"name":"Save state","conclusion":"failure"}]}])=="uncertain"
    assert safety([{"steps":[{"name":"Publish what is due","conclusion":"failure"},{"name":"Save state","conclusion":"success"}]}])=="saved"
def publisher_inputs(token):
    # Missing or malformed journal must not become an empty, trusted journal.
    journal=api(SRC,"/contents/publish-journal.json?ref=main",token,missing=True,raw=True)
    schedule=api(SRC,"/contents/schedule.json?ref=main",token,raw=True)
    return schedule,journal

def publisher_runs(token):
    return api(SRC,"/actions/workflows/publish.yml/runs?branch=main&per_page=40",token).get("workflow_runs")

def publisher_recheck(token, row, latest_safe, historical_uncertain):
    """Re-read all remote state immediately before a fresh dispatch."""
    wf=api(SRC,"/actions/workflows/publish.yml",token)
    schedule,journal=publisher_inputs(token)
    # Optimizer and publisher share the existing concurrency group. Do not
    # displace an already queued or running optimizer with a fresh dispatch.
    optimizer=api(SRC,"/actions/workflows/weekly-optimizer.yml/runs?branch=main&per_page=40",token).get("workflow_runs")
    if not isinstance(optimizer,list) or any(r.get("status")!="completed" for r in optimizer):
        return "shared_concurrency_busy",[]
    runs=publisher_runs(token)
    reason,candidates=recovery.dispatch_guard(wf,runs,row.get("run_id"),latest_safe,historical_uncertain,
                                               schedule,journal,datetime.now(timezone.utc))
    if reason!="eligible": return reason,[]
    latest=max(runs,key=lambda r:ts(r["created_at"]))
    fingerprint={k:latest.get(k) for k in ("id","run_attempt","conclusion","updated_at")}
    if fingerprint!=row.get("recovery_run_fingerprint"): return "publisher_run_changed",[]
    # If the queued work changed, let the next audit re-plan rather than
    # turning a prior authorization into a different publishing attempt.
    original=set(row.get("recovery_due_ids",[]))
    if not original.intersection(x["id"] for x in candidates): return "eligible_posts_changed",[]
    return reason,candidates

def main():
    test()
    st,rt=os.environ["SOURCE_TOKEN"],os.environ["REPORT_TOKEN"]
    dry=os.environ.get("DRY_RUN","true")=="true"
    if api(DST,"",rt).get("private") is not True: raise RuntimeError("Private destination required")
    previous,sha=read("health/latest.json",rt)
    old=previous.get("incidents",{})
    optimizer_runs=previous.get("optimizer_recovery_runs",[])
    incidents,views,alerts,retries={},{},[],[]
    stamp=NOW.isoformat()
    schedule,journal=publisher_inputs(st)
    publisher_checks={}
    def record(key,reason,run=None,prior_override=None,details=None):
        prior=old.get(key,{}) if prior_override is None else prior_override
        row={"reason":reason,"first_seen":prior.get("first_seen",stamp),"last_seen":stamp,
             "attempts":prior.get("attempts",0),"last_attempt":prior.get("last_attempt"),
             "notified":prior.get("notified",False)}
        if run: row["run_id"]=run["id"]
        if details: row.update(details)
        row["action"]=action(reason,row["attempts"],row["last_attempt"])
        if row["action"]=="attention" and not row["notified"]:
            alerts.append(key); row["notified"]=True
        if row["action"]=="retry": retries.append(key)
        incidents[key]=row
    def jobs(run):
        return api(SRC,"/actions/runs/%d/jobs?per_page=100"%run["id"],st).get("jobs",[])
    for name,(maxage,active_age,inputs) in CFG.items():
        wf=api(SRC,"/actions/workflows/"+name,st)
        runs=api(SRC,"/actions/workflows/"+name+"/runs?branch=main&per_page=40",st).get("workflow_runs",[])
        prior=old.get(name,{})
        if name=="weekly-optimizer.yml":
            # Never turn a failed manual dry run into a production scheduling action.
            for r in runs:
                if r.get("event")=="workflow_dispatch" and prior.get("last_attempt") and ts(prior["last_attempt"])<=ts(r["created_at"])<=ts(prior["last_attempt"])+timedelta(hours=2) and r.get("actor",{}).get("login")=="github-actions[bot]":
                    optimizer_runs.append(r["id"])
            optimizer_runs=list(dict.fromkeys(optimizer_runs))[-30:]
            runs=[r for r in runs if r.get("event")=="schedule" or r["id"] in optimizer_runs]
        else:
            runs=[r for r in runs if r.get("event") in ("schedule","workflow_dispatch","push")]
        runs.sort(key=lambda r:r["created_at"], reverse=True)
        latest=runs[0] if runs else None
        success=next((r for r in runs if r.get("conclusion")=="success"),None)
        baseline=ts(success["created_at"]) if success else START
        reason="healthy"
        if wf.get("state")!="active": reason="disabled"
        elif latest and latest.get("status")!="completed":
            reason="waiting" if NOW-ts(latest["created_at"])<timedelta(hours=active_age) else "stuck"
        elif latest and latest.get("conclusion")=="action_required": reason="action_required"
        elif latest and latest.get("conclusion") in FAIL and ts(latest["created_at"])>=START:
            reason="failure"
            if name=="publish.yml":
                reason={"preflight":"failure","saved":"saved","uncertain":"uncertain"}[safety(jobs(latest))]
        elif NOW-baseline>timedelta(hours=maxage):
            reason="publisher_stale" if name=="publish.yml" else "stale"
        if name!="publish.yml":
            if reason in ("healthy","waiting","saved") and prior.get("last_attempt"):
                if not success or ts(success["created_at"])<ts(prior["last_attempt"]):
                    reason="waiting" if NOW-ts(prior["last_attempt"])<timedelta(hours=3) else "failure"
            views[name]={"reason":reason,"latest_run":latest["id"] if latest else None,
                "last_success":success["created_at"] if success else None}
            if reason not in ("healthy","waiting","saved"): record(name,reason,latest)
            elif reason=="waiting" and prior: incidents[name]=dict(prior,last_seen=stamp,action="wait")
            continue

        # Any unresolved recent failed publisher run with unknown checkpoint
        # outcome is a hard barrier to a recovery dispatch.
        historical_uncertain=False
        for r in runs:
            if r.get("conclusion") not in FAIL.union({"cancelled"}) or ts(r["created_at"])<max(START,NOW-timedelta(hours=48)): continue
            key="publish-run-"+str(r["id"])
            if key in old and old[key].get("reason")=="uncertain":
                incidents[key]=dict(old[key],last_seen=stamp); historical_uncertain=True
            elif safety(jobs(r))=="uncertain":
                record(key,"uncertain",r); historical_uncertain=True
        latest_safe=bool(latest and (latest.get("conclusion")=="success" or
                    (reason=="failure" and safety(jobs(latest))=="preflight")))
        gate,candidates=recovery.dispatch_guard(wf,runs,latest["id"] if latest else None,
                                                latest_safe,historical_uncertain,schedule,journal,NOW)
        due_ids=[x["id"] for x in candidates]
        details={"recovery_gate":gate,"recovery_due_ids":due_ids,
                 "recovery_run_fingerprint":{k:latest.get(k) for k in ("id","run_attempt","conclusion","updated_at")} if latest else None}
        publisher_checks={"latest_safe":latest_safe,"historical_uncertain":historical_uncertain}
        # A clean success more than 45 min ago plus a never-started post
        # overdue by 30 min is sufficient to intervene earlier than 4 hours.
        stale_for_due=(reason in ("healthy","publisher_stale") and
                       NOW-baseline>=timedelta(minutes=recovery.STALE_MINUTES))
        if gate=="eligible" and (stale_for_due or reason=="failure"):
            reason="publisher_recovery_due"
            # Bound attempts per overdue episode even if a recovery run reports
            # success without actually changing the same pending items.
            prior_ids=set(prior.get("recovery_due_ids",[]))
            if prior_ids and not prior_ids.intersection(due_ids) and success and prior.get("last_attempt") and ts(success["created_at"])>=ts(prior["last_attempt"]):
                prior={}
        elif reason=="failure": reason="publisher_recovery_blocked"
        views[name]={"reason":reason,"latest_run":latest["id"] if latest else None,
                     "last_success":success["created_at"] if success else None,
                     "recovery_gate":gate,"eligible_overdue_count":len(due_ids)}
        if reason not in ("healthy","waiting","saved"):
            record(name,reason,latest,prior_override=prior,details=details)
        elif prior and (reason=="waiting" or
                (prior.get("attempts",0)>0 and set(prior.get("recovery_due_ids",[])).intersection(due_ids))):
            # A recent run can be healthy yet leave the same work pending.
            # Keep its attempt budget until that overdue episode resolves.
            incidents[name]=dict(prior,last_seen=stamp,action="wait")

    if not isinstance(journal,dict):
        record("publication-journal","uncertain")
    else:
        for held_id,checkpoint in journal.items():
            try: overdue=NOW-ts(checkpoint["started_at"])>=timedelta(minutes=30)
            except (KeyError,ValueError,TypeError): overdue=True
            if overdue: record("held-"+str(held_id),"uncertain")
    recovering=incidents.get("publish.yml",{})
    covered=set(recovering.get("recovery_due_ids",[])) if recovering.get("action") in ("retry","wait") else set()
    for p in schedule["threads"]:
        due=ts(p["publish_at"])
        if max(START,NOW-timedelta(hours=48))<=due<=NOW-timedelta(hours=2) and p.get("status") in ("pending","partial","failed","missed"):
            if p["id"] in covered and recovery.eligible_pending(p,NOW):
                continue
            record("post-"+str(p["id"]),"overdue")
    report={"checked_at":stamp,"dry_run":dry,"workflows":views,"incidents":incidents,
        "new_attention":alerts,"planned_recoveries":retries,"optimizer_recovery_runs":optimizer_runs}
    if dry:
        _,preview_sha=read("health/dry-run.json",rt)
        save("health/dry-run.json",rt,report,preview_sha)
        if os.environ.get("PROBE_DISPATCH","false")=="true":
            api(SRC,"/actions/workflows/analytics-probe.yml/dispatches",st,"POST",{"ref":"main"})
            print("Read-only recovery dispatch permission verified.")
        print("Policy tests and private audit passed. No production retry dispatched.")
        return
    for name in retries:
        row=incidents[name]
        row["attempts"]+=1; row["last_attempt"]=stamp; row["action"]="dispatch_requested"
    sha=save("health/latest.json",rt,report,sha)
    for name in retries:
        row=incidents[name]
        if name=="publish.yml":
            try:
                gate,_=publisher_recheck(st,row,publisher_checks.get("latest_safe",False),
                                         publisher_checks.get("historical_uncertain",True))
            except RuntimeError:
                gate="recheck_unavailable"
            if gate!="eligible":
                row["action"]="recovery_deferred"; row["recheck_gate"]=gate
                # A changing queue or regular run is not a failed dispatch.
                row["attempts"]=max(0,row["attempts"]-1)
                row["last_attempt"]=old.get(name,{}).get("last_attempt")
                continue
        try:
            api(SRC,"/actions/workflows/"+name+"/dispatches",st,"POST",{"ref":"main","inputs":CFG[name][2]})
            row["action"]="dispatched"
        except RuntimeError:
            row["action"]="dispatch_failed"
            if row["attempts"]>=2 and not row["notified"]:
                alerts.append(name); row["notified"]=True
    if retries: save("health/latest.json",rt,report,sha)
    if alerts: raise SystemExit("New incident requires attention. See private analytics repository health/latest.json.")
    print("Workflow watchdog completed. No new attention required.")
if __name__=="__main__":
    try: main()
    except Exception:
        raise SystemExit("Watchdog could not complete its safe audit. Check GitHub Actions and private report.") from None
