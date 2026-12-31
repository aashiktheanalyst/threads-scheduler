"""Deterministic marketing experiments. No external AI, accounts, or sales API."""
from datetime import datetime, timedelta, date, timezone
from urllib.parse import urlencode, urlsplit, parse_qs
import re
from math import isfinite

LINKS = {
    ("ai","free"): "https://aashik22.gumroad.com/l/AutomationBlueprintFree",
    ("ai","paid"): "https://aashik22.gumroad.com/l/AIAutomationBlueprint",
    ("excel","free"): "https://aashik22.gumroad.com/l/exceldataanalystsurvivalsheet",
    ("excel","paid"): "https://aashik22.gumroad.com/l/DataanalystStarterKit",
}
NAMES={"ai":("AI Business Automation Blueprint","Quick Start resource","guided builds, prompts and trackers"),
       "excel":("Excel & Data Analyst Starter Kit","Data Analyst Survival Sheet","formula practice, SQL exercises and portfolio projects")}
TOPICS={"workflow":"building repeatable workflows","email":"handling routine email",
        "sales":"organising leads and follow-ups","finance":"organising invoice or expense records",
        "cleaning":"cleaning messy data","formula":"practising spreadsheet formulas",
        "dashboard":"building useful reports","sql":"practising business SQL queries",
        "career":"building a practical analyst portfolio"}
ANGLES=("practice","comparison","objection","demonstration")
DEMO={
    "workflow":"Example: a manual request list becomes a tracker with a trigger, an owner and an exception check.",
    "email":"Example: instead of retyping replies, classify inquiries and draft responses for human review.",
    "sales":"Example: replace scattered notes with inquiry dates, next actions and follow-up reminders.",
    "finance":"Example: replace scattered invoice notes with a register of IDs, due dates and status.",
    "cleaning":"Example: replace inconsistent records with standard fields and a duplicate check.",
    "formula":"Example: replace repeated manual lookups with a formula and a missing-value check.",
    "dashboard":"Example: replace a raw table with a report that highlights one useful business metric.",
    "sql":"Example: replace manual row filtering with a query and a check against expected totals.",
    "career":"Example: replace a list of tools on a CV with a small project describing a business problem and a measured result."
}
FIELDS=("paid_link_clicks","attributed_paid_orders","attributed_revenue_usd","free_downloads")

def number(x, integer=False):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x) and x>=0 and (not integer or int(x)==x)

def timestamp(x):
    try:
        t=datetime.fromisoformat(x.replace("Z","+00:00"))
        return t if t.tzinfo else None
    except (ValueError,TypeError,AttributeError): return None

def url_for(product,offer,entry_id,start):
    return LINKS[product,offer]+"?"+urlencode({"utm_source":"threads","utm_medium":"organic_social",
           "utm_campaign":f"weekly_{start:%Y%m%d}","utm_content":entry_id})

def inline_valid(entry):
    """Narrow opt-in for new standalone offers, never arbitrary links."""
    if entry.get("auto_format")!="inline_offer" or entry.get("auto_offer")!="paid" or entry.get("type")!="single":
        return False
    if entry.get("cta") or not isinstance(entry.get("posts"),list) or len(entry["posts"])!=1:
        return False
    key=(entry.get("auto_product"),"paid")
    if key not in LINKS: return False
    text=entry["posts"][0]
    if not isinstance(text,str) or len(text)>500 or "—" in text or "{{" in text: return False
    body,sep,url=text.rpartition("\n\n")
    if not sep or not body or "http" in body.lower() or "gumroad" in body.lower(): return False
    try:
        u=urlsplit(url); base=urlsplit(LINKS[key]); q=parse_qs(u.query,strict_parsing=True)
        campaign=q.get("utm_campaign",[""])
        return (u.scheme,u.netloc,u.path,u.fragment)==(base.scheme,base.netloc,base.path,"") and (
            len(campaign)==1 and re.fullmatch(r"weekly_\d{8}",campaign[0]) is not None
            and q=={"utm_source":["threads"],"utm_medium":["organic_social"],
                    "utm_campaign":campaign,"utm_content":[entry["id"]]})
    except (ValueError,KeyError): return False

def cta_text(product,offer,theme,angle):
    paid,free,includes=NAMES[product]
    topic=TOPICS[theme]
    if offer=="free":
        variants={
            "practice":f"Start with one small exercise in {topic}. My free {free} is a starting point.",
            "comparison":f"Not sure whether a paid resource is right for you? Try my free {free} first.",
            "objection":f"Want to practise before committing to a bigger resource? Start with my free {free}.",
            "demonstration":f"Try the checklist above, then explore my free {free} for a structured starting point."}
    else:
        variants={
            "practice":f"If {topic} is on your list, the {paid} includes {includes}. Explore what's included.",
            "comparison":f"The free {free} is a starting point. The paid {paid} brings together {includes}. Compare them before deciding.",
            "objection":f"Not sure you need a paid resource for {topic}? Start free if you're still exploring. See what's included in the {paid}.",
            "demonstration":f"Want structured practice beyond this example of {topic}? The {paid} includes {includes}."}
    return variants[angle]

def render_inline(entry,lesson,copy,url):
    # Compact genuine lesson step, not invented results or a claim that the
    # exact example appears in the paid product.
    demo=DEMO[lesson["theme"]]
    exercises=(lesson["hook"]+"\n\n"+lesson["steps"][0],lesson["steps"][0],lesson["hook"])
    if entry.get("auto_angle")=="demonstration":
        exercises=(demo+"\n\n"+lesson["steps"][0],demo, *exercises)
    for exercise in exercises:
        text="\n\n".join((exercise,copy,url))
        candidate=dict(entry,type="single",posts=[text],auto_format="inline_offer")
        candidate.pop("cta",None)
        if inline_valid(candidate): return candidate
    return None

def weekly_sales(sales,today):
    if not isinstance(sales,dict) or sales.get("verified_from_user_screenshot") is not True or sales.get("source")!="threads": return None
    try:
        a,b=date.fromisoformat(sales["period_start"]),date.fromisoformat(sales["period_end"])
    except (KeyError,ValueError,TypeError): return None
    if (b-a).days!=6 or not 1 <= (today-b).days <= 8: return None
    result={}
    for p in ("ai","excel"):
        row=sales.get(p)
        if not isinstance(row,dict): return None
        clean={k:row.get(k) if number(row.get(k),k!="attributed_revenue_usd") else None for k in FIELDS}
        c,o=clean["paid_link_clicks"],clean["attributed_paid_orders"]
        if c is not None and o is not None and o>c: return None
        result[p]=clean
    return result

def snapshot_report(data, schedule, now):
    """Optional owner-provided aggregate counters. Never infer unknowns, never
    convert screenshot-to-screenshot intervals into complete calendar weeks."""
    empty={"status":"missing_or_unverified","interval":None,"products":{},"arms":{}}
    if not isinstance(data,dict) or data.get("schema_version")!=1 or not isinstance(data.get("snapshots"),list): return empty
    valid=[]
    for s in data["snapshots"]:
        if not isinstance(s,dict) or s.get("verified_from_user_screenshot") is not True or s.get("source")!="threads" or s.get("complete_link_inventory") is not True: continue
        t=timestamp(s.get("captured_at")); links=s.get("links")
        if not t or t>now or not isinstance(links,list) or not links: continue
        rows={}
        for link in links:
            if not isinstance(link,dict): break
            ident=link.get("link_id"); p=link.get("product"); o=link.get("offer")
            if not isinstance(ident,str) or not ident or len(ident)>128 or ident in rows or not isinstance(p,str) or not isinstance(o,str) or (p,o) not in LINKS: break
            if not number(link.get("clicks"),True): break
            sid=link.get("schedule_id")
            if sid is not None and (not isinstance(sid,str) or len(sid)>128): break
            rows[ident]=link
        else:
            mapped=[r.get("schedule_id") for r in rows.values() if r.get("schedule_id_verified") is True and r.get("schedule_id")]
            if len(set(mapped))==len(mapped): valid.append((t,rows))
    valid.sort(key=lambda pair:pair[0])
    if len(valid)<2: return dict(empty,status="baseline_only" if valid else empty["status"])
    (a,old),(b,new)=valid[-2:]
    if not timedelta(days=6)<=b-a<=timedelta(days=8) or now-b>timedelta(days=8):
        return dict(empty,status="interval_not_comparable")
    if old.keys()!=new.keys(): return dict(empty,status="inventory_changed")
    scheduled={x["id"]:x for x in schedule.get("threads",[]) if isinstance(x,dict) and "id" in x}
    product_rows={p:[] for p in ("ai","excel")}; arm_rows={}
    for key,row in new.items():
        prev=old[key]
        if any(prev.get(k)!=row.get(k) for k in ("product","offer","schedule_id")): return dict(empty,status="inventory_changed")
        p,o=row["product"],row["offer"]
        delta={}
        for field in ("clicks","paid_orders","revenue_usd","free_downloads"):
            x,y=prev.get(field),row.get(field)
            if number(x,field!="revenue_usd") and number(y,field!="revenue_usd"):
                if y<x: return dict(empty,status="counter_reset_or_refund")
                delta[field]=round(y-x,8)
            else: delta[field]=None
        if delta["paid_orders"] is not None and delta["paid_orders"]>delta["clicks"]: return dict(empty,status="orders_exceed_interval_clicks")
        product_rows[p].append((o,delta))
        target=scheduled.get(row.get("schedule_id"),{})
        if (o=="paid" and target.get("auto_product")==p and target.get("auto_offer")=="paid"
                and target.get("auto_format") in ("inline_offer","thread_reply")
                and target.get("status")=="published"
                and row.get("schedule_id_verified") is True and prev.get("schedule_id_verified") is True):
            arm_rows.setdefault((p,target["auto_format"]),[]).append(delta)
    def total(rows,k):
        vals=[r[k] for r in rows]
        return sum(vals) if vals and all(v is not None for v in vals) else None
    products={}
    for p,rows in product_rows.items():
        paid=[d for o,d in rows if o=="paid"]; free=[d for o,d in rows if o=="free"]
        products[p]={"paid_link_clicks":total(paid,"clicks"),"attributed_paid_orders":total(paid,"paid_orders"),
                     "attributed_revenue_usd":total(paid,"revenue_usd"),"free_downloads":total(free,"free_downloads")}
    arms={}
    for (p,arm),rows in arm_rows.items():
        c=total(rows,"clicks"); o=total(rows,"paid_orders")
        arms[p+":"+arm]={"verified_paid_clicks":c,"verified_paid_orders":o,
                         "conversion_rate":o/c if c and o is not None else None}
    return {"status":"verified_capture_interval_not_calendar_week","interval":{"start":a.isoformat(),"end":b.isoformat()},
            "products":products,"arms":arms}

def decision(sales,snapshots,schedule,report,now):
    # Report only real comparable sales evidence; the public schedule never
    # contains private metrics or the reason for selecting an experiment.
    local=now.astimezone(timezone(timedelta(hours=5,minutes=30))).date()
    week=weekly_sales(sales,local)
    snap=snapshot_report(snapshots,schedule,now)
    evidence=week or snap.get("products",{})
    mode="exploratory_missing_attribution"
    if evidence:
        rows=[evidence.get(p,{}) for p in ("ai","excel")]
        clicks=[r.get("paid_link_clicks") for r in rows]; orders=[r.get("attributed_paid_orders") for r in rows]
        if all(number(x,True) for x in clicks+orders):
            if sum(clicks)>=20 and sum(orders)==0: mode="zero_sales_conversion_test"
            elif sum(orders)>0: mode="verified_sales_continue_testing"
            else: mode="insufficient_paid_clicks"
    # CTA visibility is a diagnostic, never an actual click.
    captured=timestamp(report.get("collected_at")) if isinstance(report,dict) else None
    eligible=[]
    if captured and timedelta(0)<=now-captured<=timedelta(days=2):
        for r in report.get("posts",[]):
            age=r.get("age_hours"); v=(r.get("cta_lifetime") or {}).get("views")
            if number(age) and 24<=age<=168 and number(v): eligible.append(v)
    visibility={"comparable_cta_posts":len(eligible),"zero_reported_cta_views":sum(v==0 for v in eligible)}
    preferred={}
    for p in ("ai","excel"):
        a=snap["arms"].get(p+":inline_offer",{}); b=snap["arms"].get(p+":thread_reply",{})
        if all(number(x.get("verified_paid_clicks"),True) and x["verified_paid_clicks"]>=20
               and number(x.get("verified_paid_orders"),True) and x["verified_paid_orders"]<=x["verified_paid_clicks"] for x in (a,b)):
            if a["verified_paid_orders"]+b["verified_paid_orders"]>=5:
                ra,rb=a["conversion_rate"],b["conversion_rate"]
                if abs(ra-rb)>=.02 and max(ra,rb)>=1.5*min(ra,rb):
                    preferred[p]="inline_offer" if ra>rb else "thread_reply"
    return {"mode":mode,"weekly_verified_commercial_metrics":week,"capture_interval_metrics":snap,
            "cta_visibility_diagnostic_not_clicks":visibility,"preferred_paid_format":preferred,
            "experiment_note":"Format and placement bundle; no causal inference. Retain both arms. Data remains private."}

def select_arm(product,counter,preferred):
    # Balanced exploration; even with sufficient evidence, give both arms
    # continuing traffic. Counts are per product, not shared between products.
    fav=preferred.get(product)
    if fav: return fav if counter%3!=2 else ("thread_reply" if fav=="inline_offer" else "inline_offer")
    return "inline_offer" if counter%2==0 else "thread_reply"
