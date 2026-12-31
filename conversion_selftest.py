"""Offline conversion tests, with synthetic counters only. No network."""
import copy, datetime as dt, json
from pathlib import Path
from unittest.mock import patch
import conversion_strategy as c
import weekly_optimizer as w
import publisher as p
import preventive_maintenance as m
from landing_review import summarize

UTC=dt.timezone.utc
NOW=dt.datetime(2027,1,8,2,33,tzinfo=UTC)
def test():
    # Stable fixture: don't make daily maintenance depend on production reserve
    # size or queue dates, which naturally change during normal operation.
    bank={"lessons":[]}
    for product,themes in (("ai",("workflow","email","sales","finance")),("excel",("formula","dashboard","sql","career","cleaning"))):
        for i in range(60):
            marker=f"{product} practice case {i}"
            bank["lessons"].append({"id":f"{product}-{i:03}","product":product,"theme":themes[i%len(themes)],
                "hook":f"Start with a clear input for {marker}.",
                "steps":[f"Record the input for {marker}.",f"Check the rule for {marker}.",
                         f"Review the exception for {marker}.",f"Verify the result for {marker}."],
                "question":f"How would you test {marker}?"})
    real={"threads":[{"id":"legacy","publish_at":"2027-01-07T09:00:00+05:30","status":"published",
                      "posts":["Legacy text"],"type":"single"}],"timezone_offset":"+05:30"}
    before=copy.deepcopy(real)
    # Preview a batch beyond the existing queue without touching any entry.
    new,summary=w.plan(real,bank,{},None,NOW,True)
    assert real==before and len(new)==35
    assert summary["commercial_strategy"]["mode"]=="exploratory_missing_attribution"
    assert all(not p.problems(x) for x in new)
    assert sum(x.get("auto_offer")=="paid" for x in new)==7
    assert sum(x.get("auto_offer")=="free" for x in new)==7
    assert {x["auto_format"] for x in new if x.get("auto_offer")=="paid"}=={"inline_offer","thread_reply"}
    assert len({x.get("auto_angle") for x in new if x.get("auto_offer")=="paid"})>=3
    assert {x.get("auto_product") for x in new if x.get("auto_offer")=="paid"}=={"ai","excel"}
    assert not any("commercial_strategy" in x or "verified_paid_clicks" in x for x in new)
    assert len({x["publish_at"] for x in new})==35
    assert not ({x["id"] for x in new}&{x["id"] for x in real["threads"]})
    for item in new:
        if item.get("auto_format")=="inline_offer":
            assert c.inline_valid(item)
            bad=copy.deepcopy(item); bad["posts"][0]=bad["posts"][0].replace("aashik22.gumroad.com","example.invalid")
            assert p.problems(bad)
            bad=copy.deepcopy(item); bad["posts"][0]+="&extra=1"
            assert p.problems(bad)
            bad=copy.deepcopy(item); bad.pop("auto_format")
            assert p.problems(bad)
    # No external link on blocked paid product; no false paid-link metric.
    blocked,_=w.plan(real,bank,{},None,NOW,True,{"ai_paid","excel_paid"})
    assert all(x["auto_format"]=="no_link" and "https:" not in " ".join(x["posts"]+[x["cta"]]) for x in blocked if x.get("auto_offer")=="paid")
    # Zero sales and low sample distinguish missing from actual zero.
    verified={"verified_from_user_screenshot":True,"source":"threads","period_start":"2027-01-01","period_end":"2027-01-07",
              "ai":{"paid_link_clicks":24,"attributed_paid_orders":0,"attributed_revenue_usd":0,"free_downloads":None},
              "excel":{"paid_link_clicks":8,"attributed_paid_orders":0,"attributed_revenue_usd":0,"free_downloads":None}}
    zero,summary=w.plan(real,bank,{},verified,NOW,True)
    assert summary["commercial_strategy"]["mode"]=="zero_sales_conversion_test"
    assert summary["sales_decision"]=="baseline_missing_or_insufficient_attribution"
    assert real==before and len(zero)==35
    for variant in (dict(verified,verified_from_user_screenshot=False),dict(verified,period_start=None),dict(verified,period_end="2027-01-08")):
        assert c.decision(variant,None,real,{},NOW)["mode"]=="exploratory_missing_attribution"
    unknown=copy.deepcopy(verified); unknown["excel"]["attributed_paid_orders"]=None
    assert c.decision(unknown,None,real,{},NOW)["mode"]!="zero_sales_conversion_test"
    # Simulated repeated screenshots; never mistaken for a date-filtered week.
    item1={"id":"fixture-one","auto_product":"ai","auto_offer":"paid","auto_format":"inline_offer","status":"published"}
    item2={"id":"fixture-two","auto_product":"ai","auto_offer":"paid","auto_format":"thread_reply","status":"published"}
    fixture={"threads":[item1,item2]}
    old=[{"link_id":"one","product":"ai","offer":"paid","schedule_id":"fixture-one","schedule_id_verified":True,"clicks":5,"paid_orders":0,"revenue_usd":0,"free_downloads":None},
         {"link_id":"two","product":"ai","offer":"paid","schedule_id":"fixture-two","schedule_id_verified":True,"clicks":7,"paid_orders":0,"revenue_usd":0,"free_downloads":None},
         {"link_id":"three","product":"excel","offer":"paid","clicks":2,"paid_orders":0,"revenue_usd":0,"free_downloads":None},
         {"link_id":"four","product":"ai","offer":"free","clicks":10,"paid_orders":None,"revenue_usd":None,"free_downloads":3}]
    nxt=copy.deepcopy(old)
    for r,clicks,orders in zip(nxt,[25,27,10,18],[5,0,0,None]):
        r["clicks"]=clicks; r["paid_orders"]=orders
    nxt[0]["revenue_usd"]=25; nxt[3]["free_downloads"]=7
    def capture(t,links): return {"captured_at":t,"source":"threads","verified_from_user_screenshot":True,"complete_link_inventory":True,"links":links}
    snaps={"schema_version":1,"snapshots":[capture("2027-01-01T02:00:00Z",old),capture("2027-01-08T02:00:00Z",nxt)]}
    delta=c.snapshot_report(snaps,fixture,NOW)
    assert delta["status"]=="verified_capture_interval_not_calendar_week"
    assert delta["products"]["ai"]=={"paid_link_clicks":40,"attributed_paid_orders":5,"attributed_revenue_usd":25,"free_downloads":4}
    assert c.decision(None,snaps,fixture,{},NOW)["preferred_paid_format"]=={"ai":"inline_offer"}
    assert c.decision(None,snaps,fixture,{},NOW)["weekly_verified_commercial_metrics"] is None
    invalid=copy.deepcopy(snaps); invalid["snapshots"][1]["links"].pop()
    assert c.snapshot_report(invalid,fixture,NOW)["status"]=="inventory_changed"
    invalid=copy.deepcopy(snaps); invalid["snapshots"][1]["links"][0]["clicks"]=1
    assert c.snapshot_report(invalid,fixture,NOW)["status"]=="counter_reset_or_refund"
    invalid=copy.deepcopy(snaps); invalid["snapshots"][1]["links"][0]["paid_orders"]=100
    assert c.snapshot_report(invalid,fixture,NOW)["status"]=="orders_exceed_interval_clicks"
    invalid=copy.deepcopy(snaps); invalid["snapshots"][1]["links"][0]["schedule_id_verified"]=False
    assert not c.decision(None,invalid,fixture,{},NOW)["preferred_paid_format"]
    assert c.snapshot_report({"schema_version":1,"snapshots":snaps["snapshots"][:1]},fixture,NOW)["status"]=="baseline_only"
    assert c.snapshot_report(None,fixture,NOW)["products"]=={}
    # CTA views are a visibility diagnostic, never sales or clicks.
    report={"collected_at":NOW.isoformat(),"posts":[{"age_hours":48,"cta_lifetime":{"views":0}},
                                                     {"age_hours":50,"cta_lifetime":{"views":200}}]}
    r=c.decision(None,None,fixture,report,NOW)
    assert r["cta_visibility_diagnostic_not_clicks"]=={"comparable_cta_posts":2,"zero_reported_cta_views":1}
    assert r["mode"]=="exploratory_missing_attribution"
    assert r["weekly_verified_commercial_metrics"] is None
    # Public page checks are bounded HTML signals; blocked content remains unknown.
    html="<html><title>AI Automation Blueprint</title><meta name='description' content='A detailed resource for people learning to build workflows with structured practice.'><body>Learning resource includes prompts, trackers and exercises for developing a practical workflow. Full access available.<button>Buy now</button></body></html>"
    h=summarize(html,"ai_paid")
    assert h["status"]=="public_html_signals_only" and h["product_identity_signal"] and h["action_label_signal"] and h["offer_detail_signal"]
    assert summarize("<title>Just a moment</title>","ai_paid")["status"]=="html_unverified"
    class Response:
        status=200
        def __enter__(self): return self
        def __exit__(self,*a): return False
        def geturl(self): return m.LINKS["ai_paid"]
        def read(self,limit): assert limit==524289; return html.encode()
    with patch.object(m,"urlopen",return_value=Response()) as mocked:
        status,h=m.public_page(m.LINKS["ai_paid"],"ai_paid")
        assert status=="reachable" and h["product_identity_signal"]
        assert mocked.call_count==1
        req=mocked.call_args.args[0]
        assert not req.has_header("Authorization") and not req.has_header("Cookie")
    # Multiple simulated weeks keep the existing five daily slots and append only.
    simulated=copy.deepcopy(real)
    for _ in range(3):
        upcoming,_=w.plan(simulated,bank,{},None,NOW,True)
        assert len(upcoming)==35 and all(not p.problems(x) for x in upcoming)
        simulated["threads"].extend(upcoming)
    assert simulated["threads"][:len(real["threads"])]==real["threads"]
    print("Conversion regression passed: append-only queue, contextual angles, safe inline URLs, offer balance, blocked links, zero/unknown sales, snapshots, attribution, commercial tests, visibility diagnostics, public HTML checks, three future weeks.")
if __name__=="__main__": test()
