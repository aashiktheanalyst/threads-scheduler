"""Offline recovery fixtures. No live publishing, GitHub dispatch, or secrets."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import copy,json,os
import publisher as p
import publisher_recovery as r
import workflow_watchdog as w

def test():
    print("Starting synthetic publishing recovery fixtures (no network or real posts).")
    now=datetime.now(timezone.utc)
    def post(ident,age,status="pending",**kwargs):
        return dict(id=ident,status=status,publish_at=(now-timedelta(minutes=age)).isoformat(),
                    posts=["Synthetic example"],type="single",**kwargs)
    eligible=post("fresh",65)
    sched={"threads":[eligible,post("expired",370),post("recent",20),post("future",-30),
                      post("missed",80,"missed"),post("published",80,"published",published_ids=["old"]),
                      post("failed",80,"failed")]}
    run={"id":1,"status":"completed","conclusion":"success","created_at":(now-timedelta(hours=2)).isoformat(),
         "updated_at":(now-timedelta(hours=2)).isoformat(),"event":"schedule","run_attempt":1}
    active={"state":"active"}
    def gate(s=sched,j={},rs=None,wf=active,safe=True,uncertain=False,expected=1):
        return r.dispatch_guard(wf,[run] if rs is None else rs,expected,safe,uncertain,s,j,now)
    result,rows=gate()
    assert result=="eligible" and [x["id"] for x in rows]==["fresh"]
    assert gate(j=None)[0]=="journal_unverified"
    assert gate(j={"other":{"part":"root"}})[0]=="uncertain_checkpoint"
    assert gate(rs=[dict(run,status="queued")])[0]=="publisher_active_or_queued"
    assert gate(rs=[run,dict(run,id=2,status="in_progress")])[0]=="publisher_active_or_queued"
    assert gate(expected=99)[0]=="publisher_run_changed"
    assert gate(safe=False)[0]=="uncertain_run"
    assert gate(uncertain=True)[0]=="uncertain_run"
    assert gate(wf={"state":"disabled_manually"})[0]=="workflow_not_active"
    assert gate(s={"threads":[post("partial",65,"partial",published_ids=["root"]),eligible]})[0]=="incomplete_or_uncertain_post"
    for fields in ({"published_ids":["root"]},{"cta_id":"reply"},{"published_at":now.isoformat()},{"last_error":"unknown"}):
        assert gate(s={"threads":[post("suspect",65,**fields),eligible]})[0]=="incomplete_or_uncertain_post"
    assert gate(s={"threads":[post("expired",361),post("future",-1)]})[0]=="no_eligible_overdue_posts"
    assert gate(s={"threads":[eligible,copy.deepcopy(eligible)]})[0]=="duplicate_schedule_ids"
    assert gate(rs=[])[0]=="runs_unverified"
    assert not r.eligible_pending(post("at-limit",361),now)
    assert not r.eligible_pending(post("young",29),now)

    # Actual publisher entry point with fully mocked I/O. Use real guarded
    # publication and confirmation logic on a temp journal; there is no API.
    with TemporaryDirectory() as tmp:
        journal=Path(tmp)/"journal.json"; journal.write_text("{}")
        d=copy.deepcopy(sched); original=copy.deepcopy(d)
        def checkpoint(_d,value): journal.write_text(json.dumps(value))
        with patch.multiple(p,JOURNAL=journal,DURABLE=True), patch.dict(os.environ,{"THREADS_ACCESS_TOKEN":"fixture-not-a-real-token"}), \
             patch.object(p,"load",return_value=d),patch.object(p,"save") as save, \
             patch.object(p,"checkpoint",side_effect=checkpoint),patch.object(p,"call",return_value={"id":"fake-user"}) as call, \
             patch.object(p,"publish_text",return_value="fake-root") as publish:
            assert p.run(recovery_only=True)==0
            assert publish.call_count==1 and call.call_count==1 and d["threads"][0]["status"]=="published"
            assert d["threads"][1:]==original["threads"][1:] and p.journal()=={}
            assert p.run(recovery_only=True)==0 and publish.call_count==1
            d["threads"][0]=copy.deepcopy(eligible)
            journal.write_text('{"other":{"part":"part-0"}}')
            assert p.run(recovery_only=True)==1 and publish.call_count==1
            journal.unlink()
            assert p.run(recovery_only=True)==1 and publish.call_count==1
            journal.write_text("{}")
            d["threads"].append(post("partial",45,"partial",published_ids=["root"]))
            assert p.run(recovery_only=True)==1 and publish.call_count==1
            d["threads"].pop()
            with patch.object(p,"DURABLE",False):
                assert p.run(recovery_only=True)==1 and publish.call_count==1
        # Time passes between selection and actual execution; no publication.
        from datetime import datetime as real_dt
        ticks=iter([now,now+timedelta(hours=6)])
        class LateClock(real_dt):
            @classmethod
            def now(cls,tz=None): return next(ticks)
        d={"threads":[post("aging",65)]}
        with patch.multiple(p,JOURNAL=journal,DURABLE=True,datetime=LateClock),patch.dict(os.environ,{"THREADS_ACCESS_TOKEN":"fixture"}), \
             patch.object(p,"load",return_value=d), patch.object(p,"call") as call,patch.object(p,"save") as save:
            assert p.run(recovery_only=True)==0
            call.assert_not_called(); save.assert_not_called()
            assert d["threads"][0]["status"]=="pending"

    # Entire watchdog: mocked network and private report persistence only.
    def audit(dry=True,prior=None,second_journal=None,second_run=None,planner_busy=False,live_journal=None,first_runs=None,preflight=False):
        saved=[]; dispatches=[]; counts={"journal":0,"runs":0,"optimizer":0}
        # Smaller fixture, no past missed incident alert in positive scenario.
        schedule={"threads":[copy.deepcopy(eligible),post("future",-30)]}
        previous={"incidents":prior or {}}
        def api(repo,path,token,method="GET",body=None,**kwargs):
            assert token in ("fixture-source","fixture-report")
            if method=="POST":
                dispatches.append((path,copy.deepcopy(body))); return {}
            if repo==w.DST and path=="": return {"private":True}
            if "contents/schedule.json" in path: return copy.deepcopy(schedule)
            if "contents/publish-journal.json" in path:
                counts["journal"]+=1
                return copy.deepcopy(second_journal if counts["journal"]>1 and second_journal is not None else live_journal if live_journal is not None else {})
            if "/runs?" in path:
                if "/publish.yml/" in path:
                    counts["runs"]+=1
                    if counts["runs"]>1 and second_run is not None:
                        return {"workflow_runs":[copy.deepcopy(second_run)]}
                    return {"workflow_runs":copy.deepcopy(first_runs if first_runs is not None else [run])}
                if "/weekly-optimizer.yml/" in path:
                    counts["optimizer"]+=1
                    if counts["optimizer"]>1 and planner_busy:
                        return {"workflow_runs":[dict(run,id=3,status="queued")]}
                return {"workflow_runs":[dict(run,id=2,created_at=now.isoformat(),updated_at=now.isoformat())]}
            if "/jobs?" in path:
                return {"jobs":[{"steps":[{"name":"Run actions/checkout@v4","conclusion":"failure"},
                                         {"name":"Publish what is due","conclusion":"skipped"}]}]} if preflight else {"jobs":[]}
            if "/actions/workflows/" in path: return {"state":"active"}
            raise AssertionError("Unexpected fixture API call")
        def save(path,token,report,sha):
            saved.append((path,copy.deepcopy(report))); return "fixture-sha"
        with patch.object(w,"NOW",now),patch.object(w,"api",side_effect=api),patch.object(w,"read",return_value=(previous,"fixture-sha")), \
             patch.object(w,"save",side_effect=save),patch.dict(os.environ,{"SOURCE_TOKEN":"fixture-source","REPORT_TOKEN":"fixture-report",
                  "DRY_RUN":"true" if dry else "false","PROBE_DISPATCH":"false"}):
            try: w.main()
            except SystemExit as e:
                assert "New incident requires attention" in str(e)
        assert saved
        return saved[-1][1],dispatches
    preview,dispatches=audit()
    assert preview["dry_run"] and preview["planned_recoveries"]==["publish.yml"] and not dispatches
    live,dispatches=audit(dry=False)
    assert dispatches==[("/actions/workflows/publish.yml/dispatches",{"ref":"main","inputs":{"recovery_only":"true"}})]
    assert live["incidents"]["publish.yml"]["action"]=="dispatched" and live["incidents"]["publish.yml"]["attempts"]==1
    for kwargs in ({"second_journal":{"other":{"started_at":now.isoformat()}}},
                   {"second_run":dict(run,id=99)},{"second_run":dict(run,status="queued")},
                   {"second_run":dict(run,run_attempt=2)},{"planner_busy":True}):
        report,dispatches=audit(dry=False,**kwargs)
        assert not dispatches and report["incidents"]["publish.yml"]["action"]=="recovery_deferred"
        assert report["incidents"]["publish.yml"]["attempts"]==0
    report,dispatches=audit(dry=False,live_journal={"other":{"started_at":now.isoformat()}})
    assert not dispatches and report["workflows"]["publish.yml"]["recovery_gate"]=="uncertain_checkpoint"
    uncertain_run=dict(run,id=9,conclusion="failure",created_at=(now-timedelta(hours=3)).isoformat())
    report,dispatches=audit(dry=False,first_runs=[run,uncertain_run])
    assert not dispatches and report["workflows"]["publish.yml"]["recovery_gate"]=="uncertain_run"
    failed_latest=dict(run,conclusion="failure")
    report,dispatches=audit(dry=False,first_runs=[failed_latest],preflight=True)
    assert dispatches==[("/actions/workflows/publish.yml/dispatches",{"ref":"main","inputs":{"recovery_only":"true"}})]
    healthy_recent=dict(run,created_at=(now-timedelta(minutes=10)).isoformat())
    report,dispatches=audit(dry=False,first_runs=[healthy_recent])
    assert not dispatches and report["workflows"]["publish.yml"]["reason"]=="healthy"
    cooldown={"publish.yml":{"attempts":1,"last_attempt":now.isoformat(),"recovery_due_ids":["fresh"]}}
    report,dispatches=audit(dry=False,prior=cooldown)
    assert not dispatches and report["incidents"]["publish.yml"]["action"]=="wait"
    exhausted={"publish.yml":{"attempts":2,"last_attempt":(now-timedelta(hours=2)).isoformat(),"recovery_due_ids":["fresh"]}}
    report,dispatches=audit(dry=False,prior=exhausted)
    assert not dispatches and report["incidents"]["publish.yml"]["action"]=="attention"
    print("Publishing recovery regression passed: stale dispatch only, no historical replay, active and shared queue guards, journal/partial/ID checks, fresh time checks, changed run deferral, one-hour cooldown, two-attempt cap, dry-run isolation and duplicate prevention.")
if __name__=="__main__": test()
