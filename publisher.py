#!/usr/bin/env python3
"""Free Threads scheduler. No dependencies, Python 3.9+.

Commands:
  python publisher.py validate              check every thread against your rules
  python publisher.py assign batch.json     put a batch of threads into the next free slots
  python publisher.py check batch.json      validate a batch file without adding it
  python publisher.py calendar              rewrite SCHEDULE.md
  python publisher.py status                what is pending, published, failed
  python publisher.py run                   publish everything that is due (the cron job runs this)
  python publisher.py run --dry             show what would be published, post nothing
  python publisher.py refresh               print a fresh 60 day token (needs THREADS_ACCESS_TOKEN)
"""
import json
import os
import re
import sys
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = os.environ.get("THREADS_API_BASE", "https://graph.threads.net/v1.0").rstrip("/")
FILE = Path(os.environ.get("SCHEDULE_FILE", "schedule.json"))
PUBLISH_WAIT = float(os.environ.get("PUBLISH_WAIT", "5"))      # seconds between create and publish
CTA_DELAY = float(os.environ.get("CTA_DELAY", "60"))           # follow-up CTA goes out this long after
MAX_LATE_HOURS = float(os.environ.get("MAX_LATE_HOURS", "6"))  # older than this and never started = missed
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "3"))
MAX_LEN = 500
ASSET_BASE = os.environ.get("ASSET_BASE", "https://raw.githubusercontent.com/aashiktheanalyst/threads-scheduler/main").rstrip("/")
CAROUSEL_POLL = float(os.environ.get("CAROUSEL_POLL", "3"))


# ---------- file helpers ----------
def hook(t):
    """First line a reader sees, for any post type."""
    if t.get("type") == "carousel":
        return (t.get("caption") or "carousel").splitlines()[0]
    return t["posts"][0].splitlines()[0]


def load():
    return json.loads(FILE.read_text(encoding="utf-8"))


def save(d):
    FILE.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def parse_ts(s):
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        raise ValueError(f"time '{s}' has no timezone offset")
    return dt


def tz_from(d):
    s = d.get("timezone_offset", "+05:30")
    sign = -1 if s[0] == "-" else 1
    h, m = s[1:].split(":")
    return timezone(sign * timedelta(hours=int(h), minutes=int(m)))


# ---------- product links (links.json) ----------
LINKS_FILE = Path(os.environ.get("LINKS_FILE", "links.json"))
PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def load_links():
    try:
        return json.loads(LINKS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def resolve_cta(t):
    """Fill {{KEY}} with the product URL if that product is live, otherwise use cta_fallback."""
    cta = t.get("cta", "")
    keys = PLACEHOLDER.findall(cta)
    if not keys:
        return cta
    links = load_links()
    if all(links.get(k, {}).get("live") for k in keys):
        return PLACEHOLDER.sub(lambda m: links[m.group(1)]["url"], cta)
    return t.get("cta_fallback", "")


# ---------- your writing rules ----------
def problems(t):
    out = []
    kind = t.get("type", "thread")
    if kind in ("single", "carousel"):
        if t.get("auto_format")=="inline_offer":
            from conversion_strategy import inline_valid
            return [] if inline_valid(t) else ["invalid tagged inline paid offer"]
        texts = []
        if kind == "single":
            if len(t.get("posts", [])) != 1:
                out.append("single post must have exactly 1 post")
            texts += [("post", x) for x in t.get("posts", [])]
        else:
            imgs = t.get("images", [])
            if not 2 <= len(imgs) <= 10:
                out.append(f"carousel has {len(imgs)} images (want 2 to 10)")
            for im in imgs:
                if not im.startswith("http") and not Path(im).exists():
                    out.append(f"image missing: {im}")
            texts.append(("caption", t.get("caption", "")))
        if t.get("cta"):
            texts.append(("cta", t["cta"]))
        for name, x in texts:
            if len(x) > MAX_LEN:
                out.append(f"{name} is {len(x)} chars (limit {MAX_LEN})")
            if "\u2014" in x:
                out.append(f"{name} has an em dash")
            if name != "cta" and ("http" in x.lower() or "gumroad" in x.lower() or "{{" in x):
                out.append(f"{name} has a link (links go in the cta)")
        return out
    posts = t.get("posts", [])
    if not 2 <= len(posts) <= 6:
        out.append(f"has {len(posts)} posts (want 2 to 6)")
    texts = [(f"post {i + 1}", p) for i, p in enumerate(posts)]
    if t.get("cta"):
        texts.append(("cta", t["cta"]))
    for name, x in texts:
        if len(x) > MAX_LEN:
            out.append(f"{name} is {len(x)} chars (limit {MAX_LEN})")
        if "—" in x:
            out.append(f"{name} has an em dash")
    for i, p in enumerate(posts[1:], 2):
        if re.search(r"^\s*[-•*]\s", p, re.M):
            out.append(f"post {i} has a bullet point")
    for i, p in enumerate(posts, 1):
        if "gumroad" in p.lower() or "http" in p.lower() or "{{" in p:
            out.append(f"post {i} has a link in the body (links go in the cta)")
    keys = PLACEHOLDER.findall(t.get("cta", ""))
    if keys:
        links = load_links()
        for k in keys:
            if k not in links:
                out.append(f"cta uses {{{{{k}}}}} which is not in links.json")
        fb = t.get("cta_fallback", "")
        if not fb:
            out.append("cta has a product link but no cta_fallback")
        elif len(fb) > MAX_LEN or "\u2014" in fb or "http" in fb or "{{" in fb:
            out.append("cta_fallback must be under 500 chars with no em dash or link")
    return out


def validate(d=None, quiet=False):
    d = d or load()
    bad = 0
    for t in d["threads"]:
        if t.get("status") not in (None, "pending"):
            continue
        p = problems(t)
        if p:
            bad += 1
            print(f"{t.get('id', '?')}: " + "; ".join(p))
    if not quiet:
        print("all good" if not bad else f"{bad} thread(s) need fixing")
    return bad


# ---------- Durable publication checkpoint ----------
JOURNAL = Path("publish-journal.json")
DURABLE = os.environ.get("DURABLE_PUBLISH") == "1"

def journal():
    return json.loads(JOURNAL.read_text()) if JOURNAL.exists() else {}

def checkpoint(d, value):
    if not DURABLE:
        return
    JOURNAL.write_text(json.dumps(value, indent=2)+"\n", encoding="utf-8")
    save(d)
    subprocess.run(["git","add","--",str(FILE),str(JOURNAL)],check=True)
    if subprocess.run(["git","diff","--cached","--quiet"]).returncode:
        subprocess.run(["git","commit","-m","Checkpoint publication state"],check=True)
        subprocess.run(["git","pull","--rebase","origin","main"],check=True)
        subprocess.run(["git","push","origin","HEAD:main"],check=True)

def guarded_publish(d, t, kind, publish):
    if not DURABLE:
        return publish()
    value=journal()
    if t["id"] in value:
        raise RuntimeError("Uncertain publication requires reconciliation")
    value[t["id"]]={"part":kind,"started_at":datetime.now(timezone.utc).isoformat()}
    checkpoint(d,value)
    return publish()

def confirmed(d,t):
    if DURABLE:
        value=journal()
        value.pop(t["id"],None)
        checkpoint(d,value)
    else:
        save(d)

# ---------- Threads API ----------
def call(method, path, token, params=None):
    params = dict(params or {})
    params["access_token"] = token
    url = path if path.startswith("http") else f"{API}/{path}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Threads API HTTP {e.code}") from None


def publish_text(user_id, token, text, reply_to=None):
    params = {"media_type": "TEXT", "text": text}
    if reply_to:
        params["reply_to_id"] = reply_to
    container = call("POST", f"{user_id}/threads", token, params)
    time.sleep(PUBLISH_WAIT)
    return call("POST", f"{user_id}/threads_publish", token, {"creation_id": container["id"]})["id"]


def wait_ready(token, cid, tries=30):
    for _ in range(tries):
        r = call("GET", cid, token, {"fields": "status,error_message"})
        s = r.get("status")
        if s == "FINISHED":
            return
        if s in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {cid} {s}: {r.get('error_message', '')}")
        time.sleep(CAROUSEL_POLL)
    raise RuntimeError(f"container {cid} not ready in time")


def publish_carousel(user_id, token, images, caption):
    kids = []
    for img in images:
        url = img if img.startswith("http") else f"{ASSET_BASE}/{img}"
        c = call("POST", f"{user_id}/threads", token,
                 {"media_type": "IMAGE", "image_url": url, "is_carousel_item": "true"})
        kids.append(c["id"])
    for k in kids:
        wait_ready(token, k)
    c = call("POST", f"{user_id}/threads", token,
             {"media_type": "CAROUSEL", "children": ",".join(kids), "text": caption})
    wait_ready(token, c["id"])
    return call("POST", f"{user_id}/threads_publish", token, {"creation_id": c["id"]})["id"]


# ---------- commands ----------
def run(dry=False, recovery_only=False):
    d = load()
    now = datetime.now(timezone.utc)
    held = journal() if DURABLE and not dry and not recovery_only else {}
    due = [] if recovery_only else sorted(
        (t for t in d["threads"] if t["id"] not in held
         if t["status"] in ("pending", "partial") and parse_ts(t["publish_at"]) <= now),
        key=lambda t: t["publish_at"],
    )
    if recovery_only:
        from publisher_recovery import recovery_candidates
        if not DURABLE and not dry:
            print("Recovery requires durable duplicate protection.",file=sys.stderr)
            return 1
        try: current_journal=journal() if JOURNAL.exists() else None
        except (ValueError,OSError): current_journal=None
        reason,due=recovery_candidates(d,current_journal,now,MAX_LATE_HOURS)
        if reason!="eligible":
            print("Recovery safely deferred: "+reason)
            return 0 if reason=="no_eligible_overdue_posts" else 1
    if not due:
        print("nothing due")
        return 0
    token = os.environ.get("THREADS_ACCESS_TOKEN")
    if not token and not dry:
        print("THREADS_ACCESS_TOKEN is not set", file=sys.stderr)
        return 1
    user_id, failed = None, False
    for t in due[:MAX_PER_RUN]:
        if recovery_only:
            # Re-check inside the serialized publisher, immediately before
            # each new post. A queued run may execute much later than dispatch.
            try: current_journal=journal() if JOURNAL.exists() else None
            except (ValueError,OSError): current_journal=None
            current_reason,eligible=recovery_candidates(d,current_journal,datetime.now(timezone.utc),MAX_LATE_HOURS)
            if current_reason not in ("eligible","no_eligible_overdue_posts"):
                print("Recovery safely stopped: "+current_reason)
                return 1
            if not any(x["id"]==t["id"] for x in eligible):
                continue
        if DURABLE and t["id"] in journal() and not dry:
            print("Publication held for duplicate protection.", file=sys.stderr)
            failed = True
            continue
        late = now - parse_ts(t["publish_at"])
        if t["status"] == "pending" and late > timedelta(hours=MAX_LATE_HOURS):
            t["status"] = "missed"
            save(d)
            print(f"{t['id']}: missed (more than {MAX_LATE_HOURS:g}h late)")
            continue
        if t["status"] == "partial" and late > timedelta(hours=24):
            t["status"] = "failed"
            save(d)
            print(f"{t['id']}: gave up after 24h")
            continue
        if dry:
            print(f"[dry] would publish {t['id']} ({t.get('type', 'thread')}, cta={bool(t.get('cta'))})")
            continue
        try:
            if t.get("auto_format")=="inline_offer" and problems(t):
                raise ValueError("Inline offer failed validation")
            if user_id is None:
                user_id = call("GET", "me", token, {"fields": "id"})["id"]
            ids = t.setdefault("published_ids", [])
            if t.get("type") == "carousel":
                if not ids:
                    ids.append(guarded_publish(d,t,"carousel",lambda: publish_carousel(user_id, token, t["images"], t.get("caption", ""))))
                    t["status"] = "partial"
                    confirmed(d,t)
            else:
                while len(ids) < len(t["posts"]):
                    reply_to = ids[-1] if ids else None
                    new_id = guarded_publish(d,t,"part-"+str(len(ids)),lambda: publish_text(user_id, token, t["posts"][len(ids)], reply_to))
                    ids.append(new_id)
                    t["status"] = "partial"
                    confirmed(d,t)
            cta = resolve_cta(t)
            if cta and not t.get("cta_id"):
                time.sleep(CTA_DELAY)
                t["cta_id"] = guarded_publish(d,t,"cta",lambda: publish_text(user_id, token, cta, ids[-1]))
                t["cta_used"] = "link" if "http" in cta else "fallback"
                confirmed(d,t)
            t["status"] = "published"
            t["published_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            t.pop("last_error", None)
            save(d)
            print(f"{t['id']}: published")
        except Exception as e:  # keep going, retry next run
            t["last_error"] = "Publication failed; check workflow health."
            save(d)
            print("Publication failed; see workflow health.", file=sys.stderr)
            failed = True
            if DURABLE:
                return 1
    return 1 if failed else 0


def assign(batch_path, start=None):
    d = load()
    tz = tz_from(d)
    batch = json.loads(Path(batch_path).read_text(encoding="utf-8"))
    errors = 0
    for i, item in enumerate(batch, 1):
        p = problems(item)
        if p:
            errors += 1
            print(f"batch item {i}: " + "; ".join(p))
    if errors:
        print("nothing added, fix the items above first")
        return 1
    now = datetime.now(tz)
    # --start accepts a date (2026-12-01) or a date and time (2026-11-26T18:00) to skip earlier slots
    earliest = now + timedelta(minutes=10)
    if start:
        s = datetime.fromisoformat(start)
        day = s.date()
        if "T" in start or " " in start:
            earliest = max(earliest, s.replace(tzinfo=s.tzinfo or tz))
    else:
        day = now.date()
    taken = {parse_ts(t["publish_at"]) for t in d["threads"]}

    def slots_from(day):
        while True:
            for s in d["slots"]:
                hh, mm = map(int, s.split(":"))
                yield datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
            day += timedelta(days=1)

    gen = slots_from(day)
    n = len(d["threads"])
    for item in batch:
        while True:
            ts = next(gen)
            if ts >= earliest and ts not in taken:
                break
        n += 1
        taken.add(ts)
        entry = {"id": f"t{n:03d}", "publish_at": ts.isoformat(), "status": "pending",
                 "posts": item["posts"]}
        if item.get("cta"):
            entry["cta"] = item["cta"]
        d["threads"].append(entry)
        print(f"{entry['id']}  {ts:%a %d %b %H:%M}  {item['posts'][0].splitlines()[0][:60]}")
    save(d)
    return 0


def status():
    d = load()
    counts = {}
    for t in d["threads"]:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    print(counts or "empty")
    upcoming = sorted((t for t in d["threads"] if t["status"] in ("pending", "partial")),
                      key=lambda t: t["publish_at"])
    for t in upcoming[:8]:
        print(f"  {t['id']}  {t['publish_at']}  {hook(t)[:50]}")
    for t in d["threads"]:
        if t.get("last_error"):
            print(f"  {t['id']} last error: {t['last_error']}")
    return 0


def check(path):
    """Validate a batch file without adding anything."""
    batch = json.loads(Path(path).read_text(encoding="utf-8"))
    bad = 0
    for i, item in enumerate(batch, 1):
        probs = problems(item)
        if not item.get("cta"):
            probs.append("missing cta")
        if probs:
            bad += 1
            print(f"item {i} ({item['posts'][0].splitlines()[0][:40]}): " + "; ".join(probs))
    print(f"{len(batch)} threads checked, " + ("all good" if not bad else f"{bad} need fixing"))
    return 1 if bad else 0


def calendar():
    """Write SCHEDULE.md: a readable list of upcoming and published threads."""
    d = load()
    tz = tz_from(d)
    lines = ["# Schedule", "", "Updated automatically after every run. Times are Colombo (UTC+05:30).", ""]
    counts = {}
    for t in d["threads"]:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    lines.append("**" + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + "**")
    lines.append("")

    def row(t):
        ts = parse_ts(t["publish_at"]).astimezone(tz)
        hk = hook(t).replace("|", "/")[:70]
        c = t.get("cta", "")
        cta = "link (live)" if "http" in c else ("link (waits for product)" if "{{" in c else ("text" if c else "none"))
        if "{{" in c and all(load_links().get(k, {}).get("live") for k in PLACEHOLDER.findall(c)):
            cta = "link (live)"
        return f"| {ts:%a %d %b %H:%M} | {t['id']} | {t.get('type', 'thread')} | {t['status']} | {hk} | {cta} |"

    head = ["| When | ID | Type | Status | Hook | Follow-up |", "|---|---|---|---|---|---|"]
    up = sorted((t for t in d["threads"] if t["status"] in ("pending", "partial")), key=lambda t: t["publish_at"])
    done = sorted((t for t in d["threads"] if t["status"] not in ("pending", "partial")),
                  key=lambda t: t["publish_at"], reverse=True)
    lines += ["## Upcoming", ""] + head + [row(t) for t in up]
    if done:
        lines += ["", "## Published and past", ""] + head + [row(t) for t in done]
    Path("SCHEDULE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"SCHEDULE.md written ({len(up)} upcoming)")
    return 0


def refresh():
    token = os.environ.get("THREADS_ACCESS_TOKEN")
    if not token:
        print("set THREADS_ACCESS_TOKEN first", file=sys.stderr)
        return 1
    root = API.rsplit("/v", 1)[0]
    r = call("GET", f"{root}/refresh_access_token", token, {"grant_type": "th_refresh_token"})
    print("new token (put it in the THREADS_ACCESS_TOKEN secret):")
    print(r["access_token"])
    print(f"valid for about {r.get('expires_in', 0) // 86400} days")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    args = sys.argv[2:]
    if cmd == "validate":
        sys.exit(1 if validate() else 0)
    elif cmd == "assign":
        start = args[args.index("--start") + 1] if "--start" in args else None
        sys.exit(assign(args[0], start))
    elif cmd == "check":
        sys.exit(check(args[0]))
    elif cmd == "calendar":
        sys.exit(calendar())
    elif cmd == "status":
        sys.exit(status())
    elif cmd == "run":
        sys.exit(run(dry="--dry" in args, recovery_only="--recover-pending" in args or os.environ.get("RECOVERY_ONLY")=="true"))
    elif cmd == "refresh":
        sys.exit(refresh())
    else:
        print(__doc__)
        sys.exit(1)
