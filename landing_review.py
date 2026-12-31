"""Bounded, unauthenticated public-page signals; no checkout, account or API."""
from html.parser import HTMLParser
import re

class VisibleSignals(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.title=[]; self.description=[]; self.buttons=[]
        self.skip=0; self.in_title=False; self.in_button=False
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag in ("script","style","noscript","template"): self.skip+=1
        if self.skip: return
        if tag=="title": self.in_title=True
        if tag=="button" or attrs.get("role")=="button": self.in_button=True
        if tag=="meta" and attrs.get("name",attrs.get("property","")).lower() in ("description","og:description"):
            self.description.append(attrs.get("content","") or "")
    def handle_endtag(self,tag):
        if tag in ("script","style","noscript","template") and self.skip: self.skip-=1
        if tag=="title": self.in_title=False
        if tag in ("button","a"): self.in_button=False
    def handle_data(self,data):
        if self.skip: return
        self.parts.append(data)
        if self.in_title: self.title.append(data)
        if self.in_button: self.buttons.append(data)

def summarize(html,product_key):
    p=VisibleSignals()
    try: p.feed(html)
    except Exception: return {"status":"html_unverified"}
    norm=lambda a:" ".join(" ".join(a).lower().split())
    body=norm(p.parts); headline=norm(p.title); desc=norm(p.description); buttons=norm(p.buttons)
    # Public HTML may be incomplete or a protection/interstitial page.
    if len(body)<80 or any(v in headline for v in ("just a moment","access denied","captcha","please wait")):
        return {"status":"html_unverified"}
    terms={"ai_paid":("automation","blueprint"),"ai_free":("automation","blueprint"),
           "excel_paid":("data analyst","starter kit"),"excel_free":("data analyst","survival sheet")}[product_key]
    return {"status":"public_html_signals_only",
            "product_identity_signal":all(t in (headline+" "+body) for t in terms),
            "description_present":len(desc)>=40,
            "action_label_signal":bool(re.search(r"\b(buy|purchase|get|download|add to cart|i want this)\b",buttons)),
            "offer_detail_signal":bool(re.search(r"\b(includes|included|contains|inside|you get|what you|templates|exercises|guide|prompts|trackers)\b",body)),
            "free_or_paid_wording_signal":bool(re.search(r"\b(free|paid|full access|starter|quick start)\b",body)),
            "limitation":"Heuristic public HTML only; absent signal may mean dynamic content. No checkout or conversion claim."}
