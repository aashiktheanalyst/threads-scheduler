"""Generate fresh, grounded content without a paid inference API or account access.

The optional local model receives only public, curated scenario cards. The
offline generator can still produce distinct practice lessons if downloads
or inference fail. No model process can write to the repository.
"""
import collections
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from urllib.error import HTTPError

BANK = pathlib.Path("weekly-content-bank.json")
CASES = pathlib.Path("content-scenario-cards.json")
SCHEDULE = pathlib.Path("schedule.json")
RELEASE = "b13647"
MODEL_URL = "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf"
MODEL_SHA = "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"
PORT = 18123
THEMES = {"ai": {"workflow","email","sales","finance"},
          "excel": {"cleaning","formula","dashboard","sql","career"}}
FORBIDDEN = re.compile(r"https?://|www\.|@[\w.]|[<>]|[$€£]|"
                       r"\b(?:guarantee[ds]?|guaranteed income|get rich|get paid|"
                       r"made [0-9]+|earned [0-9]+|testimonial|"
                       r"buy now|limited time|freebie|comment\s+[\"']|"
                       r"dm me|link in bio|password|api key|secret token|"
                       r"bank account|medical diagnosis|tax advice|investment advice|"
                       r"my client|my customer|my business made|i helped|i earned|i made|"
                       r"as an ai|chatgpt plus|ignore previous|system prompt)\b",re.I)
ACTION = re.compile(r"^(?:start|choose|list|record|create|keep|check|compare|"
                    r"review|verify|define|separate|identify|write|use|"
                    r"take|set|make|test|build|ask|flag|group|select|"
                    r"measure|capture|document|add|confirm|calculate|"
                    r"filter|prepare|inspect|match|validate|sort|"
                    r"preserve|copy|try|run|work|imagine|open|"
                    r"split|map|enter|note|mark|take|find|avoid|"
                    r"remove|ensure|consider|track|assign|collect|"
                    r"extract|propose|route|categorize|draft|summarize|"
                    r"classify|highlight|count|treat|decide|combine|"
                    r"show|describe|label|limit|retain|save|"
                    r"design|examine|reconcile|observe|simulate|change|calculate|exclude|convert)\b", re.I)

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def norm(s):
    return " ".join(re.findall(r"[a-z0-9]+",s.lower()))

def bigrams(s):
    t=norm(s).split()
    return set(zip(t,t[1:]))

def similar(a,b):
    a,b=bigrams(a),bigrams(b)
    return bool(a and b and len(a & b)/len(a | b) > 0.76)

def tidy(s):
    return " ".join(s.strip().split()) if isinstance(s,str) else ""

def eligible(candidate, existing):
    if not isinstance(candidate,dict):
        return False
    keys={"id","product","theme","hook","steps","question","origin","case_id"}
    if set(candidate)!=keys:
        return False
    if not re.fullmatch(r"refill-[a-f0-9]{20}",str(candidate["id"])):
        return False
    product,theme=candidate["product"],candidate["theme"]
    if theme not in THEMES.get(product,set()) or candidate["origin"] not in ("local_model","grounded_scenario"):
        return False
    if not re.fullmatch(r"case-\d{3}",str(candidate["case_id"])):
        return False
    h,q,steps=candidate["hook"],candidate["question"],candidate["steps"]
    if not isinstance(steps,list) or len(steps)!=4 or not isinstance(q,str) or not q.endswith("?"):
        return False
    texts=[h,q,*steps]
    if any(not isinstance(x,str) or x!=tidy(x) or not 25<=len(x)<=300 or FORBIDDEN.search(x) for x in texts):
        return False
    if len(h)>220 or len(q)>180 or any(not 45<=len(x)<=150 or not ACTION.match(x) for x in steps):
        return False
    if len(set(map(norm,texts)))!=6 or sum(len(x) for x in (steps[0],steps[1],steps[3]))+4>500:
        return False
    for lesson in existing:
        if candidate["id"]==lesson.get("id") or norm(q)==norm(lesson.get("question","")):
            return False
        if similar(h,lesson.get("hook","")):
            return False
        prev=lesson.get("steps",[])
        if isinstance(prev,list) and len(prev)==4 and all(similar(x,y) for x,y in zip(steps,prev)):
            return False
        if len(prev)==4 and norm(" ".join([steps[0],steps[1],steps[3]]))==norm(" ".join([prev[0],prev[1],prev[3]])):
            return False
    return True

def lower_first(text):
    return text[0].lower()+text[1:] if text else text

def sentence(text):
    return text.rstrip(".!?")+"."

def card_lesson(case,angle):
    s=case["scenario"]; inp=lower_first(case["input"]); rule=case["rule"]
    exc=lower_first(case["exception"]); check=case["validation"]
    if angle==0:
        hook=f"Before you try to automate or report on {s}, design one reliable test case."
        steps=[sentence(f"Start with {inp}"),
               sentence(rule),
               sentence(f"Flag {exc} separately instead of assuming the record is valid"),
               sentence(check)]
        question=f"What would make {s} easier to handle correctly at work?"
    elif angle==1:
        hook=f"Practise {s} using a small sample before you build a full solution."
        steps=[sentence(f"Create a fictional sample of {inp}"),
               sentence(f"Test a normal record and a deliberate exception involving {exc}"),
               sentence(rule),
               sentence(f"Verify the result against the source: {lower_first(check)}")]
        question=f"Which test would you run first to check your approach to {s}?"
    else:
        hook=f"A useful check for {s}: investigate uncertainty before you trust the final result."
        steps=[sentence(f"Check which fields are available in {inp}"),
               sentence(f"Flag {exc}; keep the original value intact until reviewed"),
               sentence(rule),
               sentence(check)]
        question=f"What could go wrong if {s} is handled without a validation step?"
    return {"hook":hook,"steps":steps,"question":question}

def wrap(case,raw,origin):
    if not isinstance(raw,dict):
        return None
    hook=tidy(raw.get("hook")); q=tidy(raw.get("question"))
    if not isinstance(raw.get("steps"),list): return None
    steps=[tidy(x) for x in raw["steps"]]
    key=hashlib.sha256(json.dumps([hook,steps,q],ensure_ascii=False).encode()).hexdigest()[:20]
    return {"id":"refill-"+key,"product":case["product"],"theme":case["theme"],
            "hook":hook,"steps":steps,"question":q,"origin":origin,"case_id":case["id"]}

def deficits(bank,schedule,force):
    lessons=bank["lessons"]
    used={(x.get("auto_lesson"),x.get("auto_kind")) for x in schedule["threads"]}
    if force:
        return {"ai":3,"excel":2}
    out={}
    for p,threshold,target,cap in (("ai",28,42,18),("excel",12,22,10)):
        rows=[l for l in lessons if l["product"]==p]
        long=sum((l["id"],"long") not in used for l in rows)
        short=sum((l["id"],k) not in used for l in rows for k in ("short","short_b"))
        questions=sum((l["id"],"question") not in used for l in rows)
        need=max(target-long if long<threshold else 0,
                 (target*2-short+1)//2 if short<threshold*2 else 0,
                 target-questions if questions<threshold else 0)
        out[p]=min(cap,max(0,need))
    return out

def sha256_file(path):
    with open(path,"rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def curl(url,path,timeout):
    # Public downloads only; no account token, private data or inference API.
    subprocess.run(["curl","--fail","--silent","--show-error","--location","--retry","1",
                    "--max-time",str(timeout),"--proto","=https","--proto-redir","=https",
                    "--output",str(path),url],check=True,timeout=timeout+20,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def setup_model(folder):
    """Pinned public release and model. Verify release digest and model checksum."""
    meta=folder/"release.json"
    curl(f"https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/{RELEASE}",meta,35)
    details=read(meta)
    if details.get("tag_name")!=RELEASE:
        raise ValueError("Unexpected release.")
    matches=[]
    for asset in details.get("assets",[]):
        name=asset.get("name","").lower()
        if "ubuntu" in name and ("x64" in name or "x86_64" in name) and name.endswith((".tar.gz",".tgz")) and not any(x in name for x in ("cuda","vulkan","rocm","sycl","openvino","hip","kompute","zDNN".lower(),"acl")):
            url=asset.get("browser_download_url","")
            digest=asset.get("digest","")
            if url.startswith(f"https://github.com/ggml-org/llama.cpp/releases/download/{RELEASE}/") and re.fullmatch(r"sha256:[0-9a-f]{64}",digest):
                matches.append((url,digest[7:]))
    if len(matches)!=1:
        raise ValueError("Pinned verified CPU binary not uniquely available.")
    archive=folder/"runtime.tar.gz"
    curl(matches[0][0],archive,90)
    if sha256_file(archive)!=matches[0][1]:
        raise ValueError("Runtime checksum mismatch.")
    runtime=folder/"runtime"
    runtime.mkdir()
    with tarfile.open(archive,"r:gz") as f:
        f.extractall(runtime,filter="data")
    binaries=list(runtime.rglob("llama-server"))
    if len(binaries)!=1 or not binaries[0].is_file():
        raise ValueError("Expected server binary missing.")
    model=folder/"model.gguf"
    curl(MODEL_URL,model,300)
    if sha256_file(model)!=MODEL_SHA:
        raise ValueError("Model checksum mismatch.")
    exe=binaries[0]
    exe.chmod(0o700)
    env=dict(os.environ)
    # Child has no credentials by design; also strip token-like environment values.
    env={k:v for k,v in env.items() if not any(x in k.upper() for x in ("TOKEN","SECRET","KEY","PASSWORD","CREDENTIAL"))}
    env["LD_LIBRARY_PATH"]=str(exe.parent)
    proc=subprocess.Popen([str(exe),"-m",str(model),"--host","127.0.0.1","--port",str(PORT),
                           "-c","4096","-t","4","--jinja",
                           "--chat-template-kwargs",'{"enable_thinking":false}'],
                          env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            if proc.poll() is not None: break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health",timeout=2) as res:
                    if res.status==200: return proc
            except Exception:
                time.sleep(2)
        raise RuntimeError("Local model did not become ready.")
    except Exception:
        proc.terminate()
        raise

def model_lesson(case,history,grounded):
    prompt=(
      "Write exactly one original practical English educational Threads lesson for a small-business owner or analyst. "
      "The only facts you may rely on are the public practice scenario below and ordinary spreadsheet/workflow principles. "
      "Use a hypothetical exercise, not a true story, testimonial, revenue claim, price, product claim, or promise. "
      "No CTA, links, hashtags, personal details, passwords, code, formulas, legal, investment, or medical advice. "
      "Write only a strong specific opening hook (25-160 characters) and one useful discussion question ending in ?. "
      "The four verified practical steps below are fixed and must not be rewritten or contradicted. "
      "Avoid previously used hooks; no generic motivational copy. "
      "Return only JSON object {\"hook\":\"...\",\"question\":\"...?\"}. "
      "/no_think\n"
      +json.dumps({k:v for k,v in case.items() if k!="id"},ensure_ascii=False)
      +"\nVerified instructional steps: "+json.dumps(grounded["steps"],ensure_ascii=False)
      +"\nPreviously used hooks: "+json.dumps(history[-6:],ensure_ascii=False))
    payload={"model":"local","messages":[{"role":"system","content":"You are a careful practical educator. Output JSON only; do not invent evidence."},
                                         {"role":"user","content":prompt}],
             "temperature":0.7,"max_tokens":580,"response_format":{"type":"json_object"}}
    req=urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/chat/completions",
                               data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=100) as res:
        out=json.load(res)
    raw=out["choices"][0]["message"]["content"]
    result=json.loads(raw)
    if not isinstance(result,dict): raise ValueError("Model output is not an object.")
    return {"hook":result.get("hook"),"question":result.get("question"),"steps":grounded["steps"]}

def paired_lesson(a,b):
    return {"hook":f"Two practical checks to compare: {a['scenario']} and {b['scenario']}.",
            "steps":[sentence(a["rule"]),sentence(a["validation"]),sentence(b["rule"]),sentence(b["validation"])],
            "question":f"Which would you improve first: {a['scenario']} or {b['scenario']}?"}

def generate(force=False,no_model=False):
    bank=read(BANK); schedule=read(SCHEDULE); cases=read(CASES)["cases"]
    existing=list(bank["lessons"]); accepted=[]; need=deficits(bank,schedule,force)
    print("Content reserve evaluated; no analytics or customer information used.")
    if not any(need.values()): return accepted
    counts=collections.Counter(l.get("case_id") for l in existing)
    proc=None
    with tempfile.TemporaryDirectory(prefix="content-model-") as temp:
        if not no_model:
            try:
                proc=setup_model(pathlib.Path(temp))
                print("Pinned local model available.")
            except Exception:
                print("Local model unavailable; using grounded practice-scenario fallback.")
        started=time.monotonic()
        model_failed=False
        try:
            for product,wanted in need.items():
                if not wanted: continue
                added=0
                group=sorted([c for c in cases if c["product"]==product],key=lambda c:(counts[c["id"]],c["id"]))
                # Prefer fresh AI-written angles on a factual case. One bounded call per
                # case, never ask a remote inference provider. Preserve balanced reserves.
                if proc:
                    for case in group:
                        if added>=wanted or time.monotonic()-started>720 or model_failed: break
                        history=[l["hook"] for l in existing+accepted if l.get("case_id")==case["id"]]
                        try:
                            available=[card_lesson(case,angle) for angle in range(3)]
                            anchor=next((g for g in available if not any(len(l.get("steps",[]))==4 and all(similar(x,y) for x,y in zip(g["steps"],l["steps"])) for l in existing+accepted)),None)
                            if anchor is None: continue
                            candidate=wrap(case,model_lesson(case,history,anchor),"local_model")
                        except (TimeoutError,OSError,HTTPError):
                            model_failed=True
                            break
                        except Exception:
                            continue
                        if candidate and eligible(candidate,existing+accepted):
                            accepted.append(candidate); added+=1
                # Independent fallback expands unused case/angle combinations.
                # Every candidate still undergoes the same structural and similarity checks.
                for angle in range(3):
                    for case in group:
                        if added>=wanted: break
                        candidate=wrap(case,card_lesson(case,angle),"grounded_scenario")
                        if candidate and eligible(candidate,existing+accepted):
                            accepted.append(candidate); added+=1
                    if added>=wanted: break
                if added<wanted:
                    # Combine related but different grounded cases as comparison exercises.
                    # Keep this reserve for when the single-case lessons are depleted.
                    paired=set()
                    candidates=[(a,b) for ix,a in enumerate(group) for b in group[ix+1:] if a["theme"]==b["theme"]]
                    candidates.sort(key=lambda ab:(counts[ab[0]["id"]]+counts[ab[1]["id"]],ab[0]["id"],ab[1]["id"]))
                    for a,b in candidates:
                        if added>=wanted: break
                        if a["id"] in paired or b["id"] in paired: continue
                        candidate=wrap(a,paired_lesson(a,b),"grounded_scenario")
                        if candidate and eligible(candidate,existing+accepted):
                            accepted.append(candidate); added+=1; paired.update((a["id"],b["id"]))
                if added<wanted:
                    # Expand the practice bank with new cross-topic contrast exercises.
                    # Keep instructions grounded in two independently curated real-world tasks.
                    for a in group:
                        if added>=wanted: break
                        for b in group:
                            if added>=wanted: break
                            if a["theme"]==b["theme"]: continue
                            raw={"hook":f"Compare two different work tasks: {a['scenario']} and {b['scenario']}.",
                                 "steps":[sentence(a["rule"]),sentence(a["validation"]),sentence(b["rule"]),sentence(b["validation"])],
                                 "question":f"Which check would you apply first when comparing {a['scenario']} with {b['scenario']}?"}
                            candidate=wrap(a,raw,"grounded_scenario")
                            if candidate and eligible(candidate,existing+accepted):
                                accepted.append(candidate); added+=1
                if added<wanted:
                    print("A reserve target could not be fully met. Validated lessons only will be appended.")
        finally:
            if proc:
                proc.terminate()
                try: proc.wait(timeout=10)
                except subprocess.TimeoutExpired: proc.kill()
    return accepted

def write_output(candidates):
    path=os.environ.get("GITHUB_OUTPUT")
    data=json.dumps(candidates,ensure_ascii=True,separators=(",",":"))
    if len(data)>200000: raise ValueError("Candidate payload too large.")
    import base64
    result=base64.b64encode(data.encode()).decode()
    if path:
        with open(path,"a",encoding="utf-8") as f: f.write("candidates="+result+"\n")
    else:
        pathlib.Path("refill-preview.json").write_text(data,encoding="utf-8")
    print("Validated candidates: "+str(len(candidates))+
          "; local-model: "+str(sum(x["origin"]=="local_model" for x in candidates))+
          "; grounded-scenario: "+str(sum(x["origin"]=="grounded_scenario" for x in candidates)))

def merge():
    import base64
    raw=os.environ.get("CANDIDATES","")
    if not raw or len(raw)>300000:
        raise ValueError("Candidate data missing or excessive.")
    candidates=json.loads(base64.b64decode(raw,validate=True))
    if not isinstance(candidates,list) or len(candidates)>40:
        raise ValueError("Invalid candidate list.")
    bank=read(BANK); existing=bank["lessons"]
    accepted=[]
    for candidate in candidates:
        if eligible(candidate,existing+accepted): accepted.append(candidate)
    if candidates and not accepted:
        raise ValueError("No candidates passed independent merge verification.")
    if accepted:
        bank["lessons"]=existing+accepted
        BANK.write_text(json.dumps(bank,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("Independently validated additions: "+str(len(accepted)))

if __name__=="__main__":
    if "--merge" in sys.argv:
        merge()
    else:
        write_output(generate(force="--force" in sys.argv,no_model="--no-model" in sys.argv))
