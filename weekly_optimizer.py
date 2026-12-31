"""Append fresh weekly content using private measurements, never rewrite queued posts."""
import base64
import collections
import copy
import datetime as dt
import json
import math
import os
import re
import statistics
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SRC = "aashiktheanalyst/threads-scheduler"
DST = "aashiktheanalyst/threads-sales-analytics"
GH = "https://api.github.com"
TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))
import conversion_strategy as conversion
from conversion_strategy import LINKS
import publisher
KEYWORDS = {
    "finance": r"\binvoice|payment|overdue|expense|cash flow|budget",
    "email": r"\bemail|inbox|customer reply|message",
    "sales": r"\blead|follow.up|customer enquir|sales workflow|marketing|offer",
    "cleaning": r"\bcleaning|messy data|duplicate|power query|data quality",
    "formula": r"\bformula|xlookup|pivot|conditional formatting|spreadsheet error",
    "dashboard": r"\bdashboard|chart|inventory report",
    "sql": r"\bsql|join|query",
    "career": r"\bportfolio|interview|cv template|analyst job",
    "workflow": r"\bautomation|automate|workflow|process|repetitive",
}

def numeric(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0

def parse_time(s):
    try:
        out = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return out if out.tzinfo else None
    except (ValueError, TypeError):
        return None

def theme_of(entry):
    theme = entry.get("auto_theme")
    if theme in KEYWORDS:
        return theme
    text = " ".join(str(x) for x in entry.get("posts", [])[:1]).lower()
    matched = [k for k, p in KEYWORDS.items() if re.search(p, text)]
    return matched[0] if len(matched) == 1 else None

def performance(report, schedule, now):
    captured = parse_time(report.get("collected_at")) if isinstance(report, dict) else None
    if not captured or not dt.timedelta(0) <= now - captured <= dt.timedelta(days=2):
        return {}, "missing_or_stale"
    lookup = {x["id"]: x for x in schedule["threads"]}
    cohorts = collections.defaultdict(list)
    records = []
    for row in report.get("posts", []):
        entry = lookup.get(row.get("schedule_id"), {})
        m = row.get("root_lifetime") or {}
        age = row.get("age_hours")
        views = m.get("views")
        if not numeric(age) or not 24 <= age <= 168 or not numeric(views):
            continue
        # Compare only similar-aged roots, not cumulative account reach.
        bucket = int(age // 24)
        interactions = sum(m.get(k,0) for k in ("likes","replies","reposts","quotes") if numeric(m.get(k)))
        metric = views + 5 * interactions
        cohorts[bucket].append(metric)
        theme = theme_of(entry)
        if theme:
            records.append((theme, bucket, metric))
    scores = collections.defaultdict(list)
    for theme, bucket, views in records:
        group = cohorts[bucket]
        if len(group) >= 5:
            med = statistics.median(group)
            if med > 0:
                scores[theme].append(min(3, views / med))
    return {k: statistics.median(v) for k, v in scores.items() if len(v) >= 3}, "fresh"

def experiment_preference(report, schedule, now):
    if not isinstance(report,dict): return None
    captured=parse_time(report.get("collected_at"))
    if not captured or not dt.timedelta(0)<=now-captured<=dt.timedelta(days=2): return None
    entries={x["id"]:x for x in schedule["threads"]}
    groups=collections.defaultdict(list)
    for row in report.get("posts",[]):
        x=entries.get(row.get("schedule_id"),{})
        variant=x.get("auto_experiment")
        m=row.get("root_lifetime") or {}
        age=row.get("age_hours")
        if variant not in (0,1) or not numeric(age) or not 24<=age<=168 or not numeric(m.get("views")): continue
        score=m["views"]+5*sum(m.get(k,0) for k in ("likes","replies","reposts","quotes") if numeric(m.get(k)))
        groups[(variant,x.get("auto_kind"),int(age//24))].append(score)
    pairs=[]
    for (v,k,a),xs in groups.items():
        ys=groups.get((1,k,a),[])
        if v==0 and len(xs)>=3 and len(ys)>=3:
            p,q=statistics.median(xs),statistics.median(ys)
            if max(p,q)>0: pairs.append((q-p)/max(p,q))
    if len(pairs)<3: return None
    m=statistics.median(pairs)
    return 1 if m>=0.2 else (0 if m<=-0.2 else None)

def product_mix(sales, today):
    # Baseline: 10 AI and 4 Excel long threads per week. Only separately
    # attributed paid-product orders and paid-link clicks can shift this.
    base = (2, "baseline_missing_or_insufficient_attribution")
    if not isinstance(sales, dict) or sales.get("verified_from_user_screenshot") is not True or sales.get("source") != "threads":
        return base
    try:
        start = dt.date.fromisoformat(sales["period_start"])
        end = dt.date.fromisoformat(sales["period_end"])
    except (KeyError, ValueError, TypeError):
        return base
    if not (1 <= (today - end).days <= 8 and (end - start).days == 6):
        return base
    values = {}
    for product in ("ai", "excel"):
        row = sales.get(product)
        if not isinstance(row, dict):
            return base
        clicks, orders = row.get("paid_link_clicks"), row.get("attributed_paid_orders")
        if not numeric(clicks) or not numeric(orders) or int(clicks) != clicks or int(orders) != orders or clicks < 20 or orders > clicks:
            return base
        values[product] = (orders / clicks, orders)
    if sum(v[1] for v in values.values()) < 5:
        return base
    a, e = values["ai"], values["excel"]
    if e[1] >= 3 and e[0] >= 1.5 * a[0] and e[0] - a[0] >= 0.02:
        return 3, "excel_attributed_conversion_test"
    if a[1] >= 3 and a[0] >= 1.5 * e[0] and a[0] - e[0] >= 0.02:
        return 1, "ai_attributed_conversion_test"
    return 2, "baseline_no_clear_conversion_winner"

def plan(schedule, bank, report, sales, now, dry, blocked_links=(), snapshots=None):
    today = now.astimezone(TZ).date()
    old = schedule["threads"]
    if not isinstance(old, list) or len({x["id"] for x in old}) != len(old):
        raise ValueError("Schedule integrity check failed.")
    dates = [parse_time(x.get("publish_at")) for x in old]
    if any(d is None for d in dates):
        raise ValueError("Schedule contains invalid timestamps.")
    latest = max((d.astimezone(TZ).date() for d in dates), default=today-dt.timedelta(days=1))
    pending_dates = collections.Counter(d.astimezone(TZ).date() for x,d in zip(old,dates) if x.get("status") in ("pending","partial"))
    if not dry and all(pending_dates[today+dt.timedelta(days=i)] >= 5 for i in range(1,7)):
        return [], {"status":"coverage_already_sufficient","commercial_strategy":conversion.decision(sales,snapshots,schedule,report,now)}
    earliest = today if now.astimezone(TZ).time() < dt.time(8,45) else today + dt.timedelta(days=1)
    start = max(latest + dt.timedelta(days=1), earliest)
    if not dry and start > today + dt.timedelta(days=7):
        return [], {"status":"future_schedule_already_exists","commercial_strategy":conversion.decision(sales,snapshots,schedule,report,now)}
    scores, insight_status = performance(report, schedule, now)
    excel_per_kind, sales_decision = product_mix(sales, today)
    preferred=experiment_preference(report,schedule,now)
    commercial=conversion.decision(sales,snapshots,schedule,report,now)
    arms=collections.Counter(x.get("auto_product") for x in old
                             if x.get("auto_format") in ("inline_offer","thread_reply") and x.get("auto_offer")=="paid")
    angle_counts=collections.Counter((x.get("auto_product"),x.get("auto_offer")) for x in old if x.get("auto_angle"))
    format_counts=collections.Counter()
    angle_summary=collections.Counter()
    # Each day has one free and one contextual paid CTA. Space Excel offers
    # across the week; cap its shift to two additional long-form posts.
    free_excel = {1,4} if excel_per_kind == 2 else ({2} if excel_per_kind == 1 else {0,2,5})
    paid_excel = {2,5} if excel_per_kind == 2 else ({5} if excel_per_kind == 1 else {1,3,6})
    used = {(x.get("auto_lesson"),x.get("auto_kind")) for x in old}
    used_text = {x["posts"][0].strip().lower() for x in old if x.get("posts")}
    lessons = bank["lessons"]
    if len({x["id"] for x in lessons}) != len(lessons):
        raise ValueError("Content bank has duplicate lesson IDs.")
    count_theme = collections.Counter()
    count_product = collections.Counter()
    new = []
    occupied = {d.astimezone(dt.timezone.utc) for d in dates}
    seen_ids = {x["id"] for x in old}

    def choose(product, kind, day_seen):
        eligible = [l for l in lessons if l["product"] == product and ((l["id"],kind) not in used or (kind == "short" and (l["id"],"short_b") not in used))
                    and l["id"] not in day_seen and len(l.get("steps", [])) == 4]
        if not eligible:
            raise ValueError("Fresh content bank exhausted for a required product or format.")
        # Favor measured high-performing themes if enough comparable posts
        # exist, but preserve topic variety and avoid repeating a lesson daily.
        eligible.sort(key=lambda l:(-(min(1.6, scores.get(l["theme"],1.0)) - 0.35*count_theme[l["theme"]]),
                                  l["id"]))
        for l in eligible:
            if kind == "long":
                posts = [l["hook"]] + l["steps"]
            elif kind == "short":
                alternate = (l["id"],"short") in used
                posts = [l["steps"][1] + "\n\n" + l["steps"][2] if alternate else l["steps"][0] + "\n\n" + l["steps"][1] + "\n\n" + l["steps"][3]]
            else:
                posts = [l["question"]]
            if posts[0].strip().lower() in used_text:
                continue
            if any(not isinstance(p,str) or not p.strip() or len(p)>500 for p in posts):
                continue
            actual_kind = "short_b" if kind=="short" and (l["id"],"short") in used else kind
            used.add((l["id"],actual_kind))
            day_seen.add(l["id"])
            used_text.add(posts[0].strip().lower())
            count_theme[l["theme"]] += 1
            count_product[l["product"]] += 1
            return l, posts, actual_kind
        raise ValueError("No eligible nonduplicate lesson remains.")

    for i in range(7):
        day = start + dt.timedelta(days=i)
        day_seen = set()
        free_product = "excel" if i in free_excel else "ai"
        paid_product = "excel" if i in paid_excel else "ai"
        # Alternate controlled timing / offer-order tests while preserving five posts daily.
        experiment = (day.toordinal() // 7 + i) % 2 if preferred is None else (1-preferred if i in (2,5) else preferred)
        evening = "18:30" if experiment else "18:00"
        late = "22:30" if experiment else "22:00"
        offers = [(free_product,"free"),(paid_product,"paid")]
        if experiment: offers.reverse()
        formats = [
            ("09:00","short","ai",None),
            ("13:00","question","excel" if i%3==1 else "ai",None),
            (evening,"long",*offers[0]),
            ("21:00" if experiment else "20:30","short","excel" if i%3==0 else "ai",None),
            (late,"long",*offers[1]),
        ]
        for slot,kind,product,offer in formats:
            lesson, posts, actual_kind = choose(product,kind,day_seen)
            stamp = dt.datetime.combine(day,dt.time.fromisoformat(slot),TZ)
            entry_id = f"auto-{day:%Y%m%d}-{slot.replace(':','')}"
            if entry_id in seen_ids or stamp.astimezone(dt.timezone.utc) in occupied or stamp <= now:
                raise ValueError("New slot conflicts with an existing or past post.")
            seen_ids.add(entry_id)
            occupied.add(stamp.astimezone(dt.timezone.utc))
            item = {"id":entry_id,"publish_at":stamp.isoformat(),"status":"pending",
                    "type":"thread" if kind=="long" else "single","posts":posts,
                    "auto_lesson":lesson["id"],"auto_kind":actual_kind,"auto_theme":lesson["theme"],"auto_product":product,"auto_experiment":experiment,"auto_offer":offer}
            if offer:
                n=angle_counts[product,offer]
                # Extra commercial experimentation during low-data / zero-sale
                # weeks. Keep helpful education and a free entry point.
                if offer=="paid" and commercial["mode"]=="zero_sales_conversion_test":
                    angle_sequence=("comparison","objection","demonstration","comparison","objection","demonstration","practice")
                elif offer=="paid" and commercial["mode"] in ("exploratory_missing_attribution","insufficient_paid_clicks"):
                    angle_sequence=("objection","demonstration","comparison","practice","comparison","demonstration")
                else: angle_sequence=conversion.ANGLES
                angle=angle_sequence[n % len(angle_sequence)]
                angle_counts[product,offer]+=1
                item["auto_angle"]=angle
                angle_summary[angle]+=1
                item["auto_format"]="thread_reply"
                copy_text=conversion.cta_text(product,offer,lesson["theme"],angle)
                url=conversion.url_for(product,offer,entry_id,start)
                item["cta_fallback"]="Explore the resource through my profile if a useful next step for you."
                if product+"_"+offer in blocked_links:
                    item["cta"]="Save this practical checklist and test one step in your own work."
                    item["auto_format"]="no_link"
                else:
                    item["cta"]=copy_text+" "+url
                    if offer=="paid":
                        arm=conversion.select_arm(product,arms[product],commercial["preferred_paid_format"])
                        arms[product]+=1
                        if arm=="inline_offer":
                            candidate=conversion.render_inline(item,lesson,copy_text,url)
                            if candidate is not None: item=candidate
                format_counts[offer+":"+item["auto_format"]]+=1
            if publisher.problems(item):
                raise ValueError("New post fails writing or link safety validation.")
            new.append(item)
    if len(new)!=35:
        raise ValueError("Expected five posts per day for seven days.")
    return new, {"status":"planned","start_date":str(start),"end_date":str(start+dt.timedelta(days=6)),
                 "new_posts":len(new),"sales_decision":sales_decision,"insight_status":insight_status,
                 "topic_scores":scores,"product_post_counts":dict(count_product),"theme_counts":dict(count_theme),"experiment":"time_and_offer_order; contextual commercial angles; paid inline vs reply format/placement; no inferred sales","preferred_variant":preferred,
                 "commercial_strategy":commercial,"offer_format_counts":dict(format_counts),"angle_counts":dict(angle_summary),
                 "remaining_long_lessons":{p:sum(l["product"]==p and (l["id"],"long") not in used for l in lessons) for p in ("ai","excel")}}

def request(path, token, method="GET", payload=None, accept="application/vnd.github+json"):
    headers={"Authorization":"Bearer "+token,"Accept":accept,
             "User-Agent":"weekly-threads-scheduler","X-GitHub-Api-Version":"2022-11-28"}
    if payload is not None: headers["Content-Type"]="application/json"
    req=Request(GH+path,headers=headers,method=method,data=json.dumps(payload).encode() if payload is not None else None)
    try:
        with urlopen(req,timeout=30) as r:
            return r.status,json.load(r)
    except HTTPError as e:
        return e.code,None
    except Exception:
        return 0,None

def get_file(repo,path,token,optional=False):
    code,meta=request("/repos/"+repo+"/contents/"+path+"?ref=main",token,accept="application/vnd.github.object+json")
    if optional and code==404: return None,None
    if code!=200 or not isinstance(meta,dict) or not meta.get("sha"):
        raise RuntimeError("Required repository data unavailable.")
    sha=meta["sha"]
    if meta.get("encoding")!="base64":
        code,meta=request("/repos/"+repo+"/git/blobs/"+sha,token)
        if code!=200 or not isinstance(meta,dict) or meta.get("encoding")!="base64":
            raise RuntimeError("Repository blob unavailable.")
    return json.loads(base64.b64decode(meta["content"])),sha

def save_file(repo,path,token,data,sha=None):
    payload={"message":"Update weekly scheduler state" if repo==SRC else "Save private weekly optimization summary",
             "content":base64.b64encode((json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode()).decode(),"branch":"main"}
    if sha: payload["sha"]=sha
    code,_=request("/repos/"+repo+"/contents/"+path,token,"PUT",payload)
    return code in (200,201)

def main():
    dry=os.environ.get("DRY_RUN","true").lower()!="false"
    source=os.environ["SOURCE_TOKEN"]
    private=os.environ["REPORT_TOKEN"]
    status,dest=request("/repos/"+DST,private)
    if status!=200 or not isinstance(dest,dict) or dest.get("private") is not True or dest.get("full_name","").lower()!=DST.lower():
        raise RuntimeError("Reporting destination not verified private.")
    now=dt.datetime.now(dt.timezone.utc)
    report,_=get_file(DST,"reports/latest.json",private,optional=True)
    sales,_=get_file(DST,"sales/latest.json",private,optional=True)
    try:
        snapshots,_=get_file(DST,"sales/link-snapshots.json",private,optional=True)
    except json.JSONDecodeError:
        snapshots=None  # malformed optional user input must not stop scheduling
    maintenance,_=get_file(DST,"health/maintenance.json",private,optional=True)
    blocked_links={k for k,v in (maintenance or {}).get("link_failure_streak",{}).items() if v>=2}
    bank=json.loads(Path("weekly-content-bank.json").read_text(encoding="utf-8"))
    # Read schedule fresh and use a compare-and-swap SHA. No other existing
    # posts or top-level settings are modified.
    schedule,sha=get_file(SRC,"schedule.json",source)
    before=copy.deepcopy(schedule)
    try:
        new,summary=plan(schedule,bank,report,sales,now,dry,blocked_links,snapshots)
    except ValueError:
        summary={"status":"planning_blocked","reason":"Fresh content bank or schedule validation needs review."}
        new=[]
    summary["reviewed_at"]=now.isoformat()
    summary["dry_run"]=dry
    if new and not dry:
        schedule["threads"].extend(new)
        if schedule["threads"][:len(before["threads"])]!=before["threads"] or any(schedule[k]!=v for k,v in before.items() if k!="threads"):
            raise RuntimeError("Existing schedule preservation check failed.")
        if not save_file(SRC,"schedule.json",source,schedule,sha):
            summary["status"]="write_conflict_or_permission_error"
        else:
            summary["status"]="scheduled"
    elif new:
        summary["status"]="dry_run_validated"
        summary["preview"]=[{"id":x["id"],"publish_at":x["publish_at"],"type":x["type"],"posts":x["posts"],"cta":x.get("cta")} for x in new]
    path="optimization/dry-run.json" if dry else "optimization/latest.json"
    _,oldsha=get_file(DST,path,private,optional=True)
    if not save_file(DST,path,private,summary,oldsha):
        raise RuntimeError("Private optimization summary could not be saved.")
    if summary["status"] in ("planning_blocked","write_conflict_or_permission_error"):
        raise RuntimeError("Optimization stopped safely. Review private summary.")
    print("Weekly optimization completed; private summary saved. No private analytics printed.")

if __name__=="__main__":
    try: main()
    except Exception:
        print("Optimization stopped safely; inspect the private summary if available.",file=sys.stderr)
        sys.exit(1)
