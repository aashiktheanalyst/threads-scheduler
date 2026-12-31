# Free Threads scheduler

See [conversion automation and optional attribution input](CONVERSION.md) for the current sales-focused experiment design and its data limitations. See [safe publishing recovery](RECOVERY.md) for automatic delayed-publisher handling.

> **Current system (December 2026):** Automatic token renewal, weekly optimization, content-bank replenishment, private analytics, workflow recovery, and preventive maintenance are installed. The older initial setup and manual token-refresh guidance below is historical, not a routine requirement. For safe troubleshooting with Codex on a local computer, read [AGENTS.md](AGENTS.md). Never paste credentials into chat or replay a potentially published post.

Publishes your threads on a schedule straight to Threads, with the CTA posted 1 minute after each thread. Runs free on GitHub Actions. No server, no monthly fee.

## One-time setup (about 20 minutes)

### 1. Get a Threads token
1. Go to developers.facebook.com, log in, create an app (type: Other / Business).
2. Add the **Threads API** use case. Permissions needed: `threads_basic` and `threads_content_publish`.
3. App roles > Roles > add your own Threads account as a **Threads Tester**. Accept the invite on Threads (Settings > Account > Website permissions).
4. In the app dashboard (Threads API > Settings) use the **User Token Generator** for your account and copy the token.
5. Swap it for a 60 day token (run in a browser or terminal, filling in the capitals):
   `https://graph.threads.net/access_token?grant_type=th_exchange_token&client_secret=YOUR_APP_SECRET&access_token=SHORT_TOKEN`
   Copy the `access_token` from the reply.

While the app stays in development mode and you are a tester on it, you can post to your own account without app review.

### 2. Put it on GitHub
1. Create a new repository (private is fine) and upload every file in this folder, including the `.github` folder.
2. Settings > Secrets and variables > Actions > New repository secret. Name: `THREADS_ACCESS_TOKEN`. Value: the 60 day token.
3. Actions tab > enable workflows > open **publish** > Run workflow once to confirm it says "nothing due".

## Adding content
Send me the topic or the month, I write a batch file like `batch_001.json`. Then:

    python publisher.py assign batch_003.json --start 2026-12-01
    (or a start time: --start 2026-11-26T18:00:00+05:30 to skip earlier slots)
    python publisher.py validate
    git add . && git commit -m "new batch" && git push

You can also do it in the GitHub website: upload the batch, and paste the new `schedule.json` I give you.
`assign` fills the next free 09:00, 13:00 and 18:00 slots (threads). 21:00 carousels and 23:00 single posts are added as entries with "type": "carousel" (images, caption) or "single" (Colombo time) and refuses anything that breaks your rules: over 500 characters, em dashes, bullets in children, links in the body.

## Every ~50 days
Tokens last 60 days. Run `THREADS_ACCESS_TOKEN=old python publisher.py refresh`, then paste the new token into the GitHub secret. If a run fails, GitHub emails you.

## Notes
- Slots run at 03:30, 07:30, 12:30, 15:30 and 17:30 UTC. GitHub cron can be a few minutes late. Posts up to 6 hours late still go out, after that they are marked `missed`.
- A thread cut off halfway resumes where it stopped on the next run.
- If you change the slot times in `schedule.json`, change the cron hours in `.github/workflows/publish.yml` to match.
- `python publisher.py status` shows what is pending, published or failed.

## Where to see what is scheduled
There is no dashboard. Open `schedule.json` in your GitHub repo: every thread shows its time and a status (pending, published, missed, failed). The Actions tab shows each run's log. Published threads appear on your Threads profile.

## Product links (links.json)
Threads can point at a product with a token like `{{OS}}`, `{{RESET}}` or `{{BUNDLE}}`. The real URLs live in `links.json`.
- `"live": false` means the product page is not published yet. The thread posts normally and its follow-up is the thread's `cta_fallback` question instead of a link.
- Set `"live": true` once the Gumroad page is published, and every later thread posts the real link.
- Every thread with a token must have a `cta_fallback`. `python publisher.py check file.json` and `validate` enforce it.

## Seeing the schedule
`SCHEDULE.md` is a readable list of everything upcoming and published, rewritten after every run. The Follow-up column shows `link (live)`, `link (waits for product)` or `text`.
