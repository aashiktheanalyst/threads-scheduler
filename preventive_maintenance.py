"""Free daily preventive maintenance; no Gumroad credentials or account access."""
import os,json,base64,hashlib,collections
from datetime import datetime,timedelta,timezone
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from urllib.parse import urlparse
SRC="aashiktheanalyst/threads-scheduler"
DST="aashiktheanalyst/threads-sales-analytics"
NOW=datetime.now(timezone.utc)
TZ=timezone(timedelta(hours=5,minutes=30))
LINKS={
 "ai_free":"https://aashik22.gumroad.com/l/AutomationBlueprintFree",
 "ai_paid":"https://aashik22.gumroad.com/l/AIAutomationBlueprint",
 "excel_free":"https://aashik22.gumroad.com/l/exceldataanalystsurvivalsheet",
 "excel_paid":"https://aashik22.gumroad.com/l/DataanalystStarterKit"}
def api(repo,path,token,method="GET",data=None,optional=False,raw=False):
    req=Request("https://api.github.com/repos/"+repo+path,method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github.raw+json" if raw else "application/vnd.github+json",
                 "User-Agent":"threads-maintenance","Content-Type":"application/json","X-GitHub-Api-Version":"2022-11-28"})
    try:
        with urlopen(req,timeout=30) as res:
            b=res.read()
            return json.loads(b) if b else {}
    except HTTPError as e:
        if optional and e.code==404: return None
        raise RuntimeError("GitHub request failed HTTP "+str(e.code)) from None
def read(repo,path,token,optional=False):
    return api(repo,"/contents/"+path+"?ref=main",token,optional=optional,raw=True)
def write(path,value,token):
    meta=api(DST,"/contents/"+path,token,optional=True)
    body={"message":"Save preventive maintenance state","content":base64.b64encode(
        json.dumps(value,ensure_ascii=False,indent=2).encode()).decode(),"branch":"main"}
    if meta: body["sha"]=meta["sha"]
    api(DST,"/contents/"+path,token,"PUT",body)
def coverage(schedule,today):
    counts=collections.Counter(datetime.fromisoformat(p["publish_at"]).astimezone(TZ).date()
        for p in schedule["threads"] if p.get("status") in ("pending","partial"))
    days=[today+timedelta(days=i) for i in range(1,8)]
    full=[d for d in days if counts[d]>=5]
    return len(full),[d.isoformat() for d in days if counts[d]<5],max(counts,default=today)
def reserve(bank,schedule):
    import replenish_content as rc
    return rc.deficits(bank,schedule,False)
def public_page(url, key=None):
    # Same unauthenticated request as the existing availability check. Never
    # follow purchase links, log content or send account credentials.
    try:
        with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0 (compatible; ProductLinkHealth/1.0)"}),timeout=15) as res:
            h=urlparse(res.geturl()).hostname or ""
            status="reachable" if res.status==200 and (h=="gumroad.com" or h.endswith(".gumroad.com")) else "unverified"
            review={"status":"html_unverified"}
            if key and status=="reachable":
                from landing_review import summarize
                try:
                    data=res.read(524289)
                    if len(data)<=524288:
                        review=summarize(data.decode("utf-8",errors="replace"),key)
                    else: review={"status":"html_size_limit"}
                except Exception: pass
            return status,review
    except HTTPError as e:
        return ("not_found" if e.code in (404,410) else "unverified"),{"status":"html_unverified"}
    except Exception: return "unverified",{"status":"html_unverified"}
def public_link(url):
    return public_page(url)[0]
def dispatch(st,name,inputs):
    wf=api(SRC,"/actions/workflows/"+name,st)
    if wf.get("state")!="active": return "disabled"
    runs=api(SRC,"/actions/workflows/"+name+"/runs?branch=main&per_page=5",st).get("workflow_runs",[])
    if any(r.get("status")!="completed" for r in runs): return "already_running"
    api(SRC,"/actions/workflows/"+name+"/dispatches",st,"POST",{"ref":"main","inputs":inputs})
    return "dispatched"
def selftest():
    today=NOW.astimezone(TZ).date()
    mock={"threads":[{"publish_at":datetime.combine(today+timedelta(days=d),datetime.min.time(),TZ).isoformat(),"status":"pending"} for d in range(1,8) for _ in range(5)]}
    assert coverage(mock,today)[0]==7
    assert coverage({"threads":[]},today)[0]==0
    assert coverage({"threads":[dict(mock["threads"][0],status="published")]},today)[0]==0
def main():
    selftest()
    st,rt=os.environ["SOURCE_TOKEN"],os.environ["REPORT_TOKEN"]
    dry=os.environ.get("DRY_RUN","true")=="true"
    if api(DST,"",rt).get("private") is not True: raise RuntimeError("Private destination required")
    today=NOW.astimezone(TZ).date()
    prior=read(DST,"health/maintenance.json",rt,True) or {}
    schedule=read(SRC,"schedule.json",st)
    bank=read(SRC,"weekly-content-bank.json",st)
    journal=read(SRC,"publish-journal.json",st,True) or {}
    full,gaps,last=coverage(schedule,today)
    need=reserve(bank,schedule)
    page_checks={k:public_page(v,k) for k,v in LINKS.items()}
    links={k:v[0] for k,v in page_checks.items()}
    landing_review={k:v[1] for k,v in page_checks.items()}
    streak={k:(prior.get("link_failure_streak",{}).get(k,0)+1 if v=="not_found" else 0) for k,v in links.items()}
    incidents=[]
    if any(n>=2 for n in streak.values()): incidents.append("confirmed_public_product_link_unavailable")
    if any(NOW-datetime.fromisoformat(v["started_at"])>=timedelta(minutes=30) for v in journal.values()): incidents.append("publication_checkpoint_requires_reconciliation")
    # Monitor dependency availability; never upgrade executable code blindly.
    deps={}
    for repo in ("ggml-org/llama.cpp","actions/checkout","actions/create-github-app-token"):
        try:
            release=api(repo,"/releases/tags/b13647" if repo=="ggml-org/llama.cpp" else "/releases/latest",st)
            deps[repo]="available" if release.get("tag_name") else "unverified"
        except Exception: deps[repo]="unverified"
    if all(v=="unverified" for v in deps.values()): incidents.append("dependency_checks_unavailable")
    schedule_bytes=len(json.dumps(schedule,ensure_ascii=False).encode())
    if schedule_bytes>5_000_000: incidents.append("schedule_archive_migration_needed")
    # A rolling private full snapshot archives all published records and queued content.
    # Deliberately do not remove any original schedule records.
    backup={"created_at":NOW.isoformat(),"source":SRC,"schedule":schedule,"content_bank":bank}
    backup["sha256"]=hashlib.sha256(json.dumps([schedule,bank],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    if not dry:
        path="archive/"+today.strftime("%Y-%m")+".json"
        if prior.get("archive_month")!=today.strftime("%Y-%m"):
            write(path,backup,rt)
        write("backup/latest.json",backup,rt)
    recovery=dict(prior.get("recovery",{}))
    desired={}
    if any(need.values()): desired["replenish-content.yml"]={"force":"false"}
    if full<4 and last<=today+timedelta(days=4):
        desired["weekly-optimizer.yml"]={"dry_run":"false"}
    if full<4 and last>today+timedelta(days=4): incidents.append("schedule_gap_inside_existing_queue")
    recovery={k:v for k,v in recovery.items() if k in desired}
    for name in desired:
        row=recovery.setdefault(name,{"attempts":0})
        if row["attempts"]>=2: incidents.append("coverage_recovery_exhausted_"+name)
    report={"checked_at":NOW.isoformat(),"dry_run":dry,"full_days_next_seven":full,"underfilled_dates":gaps,
            "last_pending_date":last.isoformat(),"reserve_deficit":need,"public_link_status":links,
            "link_failure_streak":streak,"public_landing_page_review":landing_review,"dependency_status":deps,"journal_held_count":len(journal),
            "schedule_bytes":schedule_bytes,"archive_month":today.strftime("%Y-%m") if not dry else prior.get("archive_month"),
            "backup_sha256":backup["sha256"],"recovery":recovery,"incidents":incidents}
    path="health/maintenance-preview.json" if dry else "health/maintenance.json"
    if dry:
        write("backup/validation.json",backup,rt)
        verified=read(DST,"backup/validation.json",rt)
        if hashlib.sha256(json.dumps([verified["schedule"],verified["content_bank"]],sort_keys=True,ensure_ascii=False).encode()).hexdigest()!=backup["sha256"]:
            raise RuntimeError("Backup verification failed")
        write(path,report,rt); print("Preventive maintenance audit and fixture tests passed; no schedule or production changes."); return
    # Save the attempt state before dispatch. Keep a bounded budget per unresolved condition.
    for name,inputs in desired.items():
        row=recovery[name]
        if row["attempts"]>=2: continue
        row["attempts"]+=1
        write(path,report,rt)
        try: row["result"]=dispatch(st,name,inputs)
        except Exception: row["result"]="dispatch_failed"
        if row["result"]=="already_running": row["attempts"]-=1
    previous_incidents=set(prior.get("incidents",[]))
    write(path,report,rt)
    if set(incidents)-previous_incidents: raise SystemExit("New maintenance issue: inspect private health/maintenance.json.")
    print("Preventive maintenance completed; no new attention needed.")
if __name__=="__main__":
    try: main()
    except Exception as e:
        import traceback
        # Only exception type and source line, never request URLs or secret values.
        frames=traceback.extract_tb(e.__traceback__)
        print("Maintenance failed:",type(e).__name__, "at", [(f.name,f.lineno) for f in frames[-4:]])
        if isinstance(e,RuntimeError) and str(e).startswith("GitHub request failed HTTP "): print(str(e))
        raise SystemExit("Maintenance audit failed safely; inspect private report.") from None
