"""Offline regression tests; never use a real token or publish a real post."""
import copy,json,tempfile,pathlib,os,subprocess
from unittest.mock import patch
import datetime as dt
import publisher as p
import weekly_optimizer as w
import replenish_content as r
import preventive_maintenance as m

def main():
    m.selftest()
    bank=json.loads(pathlib.Path("weekly-content-bank.json").read_text())
    schedule={"threads":[],"timezone_offset":"+05:30"}
    before=copy.deepcopy(schedule)
    now=dt.datetime(2027,1,1,12,tzinfo=dt.timezone.utc)
    posts,summary=w.plan(schedule,bank,{},None,now,True,{"ai_free"})
    assert len(posts)==35 and schedule==before and len({x["id"] for x in posts})==35
    assert len({x["auto_experiment"] for x in posts})==2
    assert all(len(x["posts"])>=5 for x in posts if x["type"]=="thread")
    assert all("gumroad.com" not in x["cta"] for x in posts if x.get("auto_product")=="ai" and x.get("auto_offer")=="free")
    with tempfile.TemporaryDirectory() as tmp:
        p.DURABLE=True; p.JOURNAL=pathlib.Path(tmp)/"journal.json"
        def checkpoint(d,v): p.JOURNAL.write_text(json.dumps(v))
        with patch.object(p,"checkpoint",checkpoint):
            def timeout(): raise TimeoutError()
            try: p.guarded_publish({},{"id":"fixture"},"part-0",timeout)
            except TimeoutError: pass
            assert "fixture" in p.journal()
            with patch.object(p,"checkpoint",side_effect=AssertionError("Unexpected repeated call")):
                try: p.guarded_publish({},{"id":"fixture"},"part-0",lambda:"duplicate")
                except RuntimeError: pass
                else: raise AssertionError("Duplicate guard failed")
            p.confirmed({},{"id":"fixture"})
            assert not p.journal()
    today=m.NOW.astimezone(m.TZ).date()
    assert m.coverage({"threads":[]},today)[0]==0
    with patch.object(m,"api",side_effect=[{"state":"active"},{"workflow_runs":[{"status":"in_progress"}]}]) as api:
        assert m.dispatch("fixture","weekly-optimizer.yml",{"dry_run":"false"})=="already_running"
        assert api.call_count==2
    from urllib.error import HTTPError
    with patch.object(m,"urlopen",side_effect=HTTPError("https://example.invalid",404,"not found",{},None)):
        assert m.public_link(m.LINKS["ai_free"])=="not_found"
    with patch.object(m,"urlopen",side_effect=HTTPError("https://example.invalid",429,"rate limit",{},None)):
        assert m.public_link(m.LINKS["ai_free"])=="unverified"
    assert all(isinstance(x,int) and x>=0 for x in r.deficits(bank,schedule,False).values())
    import conversion_selftest
    conversion_selftest.test()
    import recovery_selftest
    recovery_selftest.test()
    print("Offline regression passed: scheduling, broken link fallback, experiments, duplicate guard, recovery concurrency, link classification, content reserve.")
if __name__=="__main__": main()
