# Conversion-focused automation (no subscription or Gumroad connection)

Existing schedules and product prices are not edited by this update. New weeks
continue to use five daily slots, one free and one paid offer per day, AI as the
primary product, and the existing replenishment and duplicate guards. The
optimizer is the only writer of new schedule entries.

## What runs automatically
- Contextual offer messaging and rotation of practice, free/paid comparisons,
  buyer objections and hypothetical demonstrations. Educational posts still
  come from the existing grounded content bank; no paid inference or invented
  results. Replenishment remains unchanged.
- Paid offers alternate between complete threads with reply CTAs and short
  standalone practical examples with an allowlisted, tagged product URL.
  This tests format/placement together, not an isolated causal effect.
  Unique entry IDs identify the UTM content; these are tags, not proof that
  Gumroad has attributed purchases. Free offers stay in educational threads.
- Unknown attribution uses exploratory messaging; sufficient verified paid
  clicks with zero orders triggers zero-sales messaging. Both keep the baseline
  mix unless the existing strict seven-day product-mix thresholds are met.
  Verified link-level outcomes can favor a format while preserving exploration.
  Engagement scores and CTA visibility are separate from paid conversion.
- Existing preventive maintenance reads the same four public landing URLs
  without login, cookies, API keys, purchases or checkout. Bounded HTML parsing
  saves heuristic identity, description, offer detail and action-label signals
  in private health/maintenance.json. A missing signal is not proof of an
  absent feature: Gumroad may render content client-side or block access.
  Review flagged page content manually if needed. Prices are never changed.
- The existing weekly optimizer and daily maintenance run offline tests on
  normal free GitHub Actions runners. Push validation is dry-run only.
  Private reports are never copied into public schedule entries or logs.

## What cannot be automated without account access
Threads views and interactions do not contain Gumroad paid-link clicks,
orders, downloads or revenue. Existing GitHub/Gumroad tracking links may be
different from generated UTM URLs; the owner must verify the association.
No script logs into Gumroad, accesses its dashboard/API, creates tracking links
or scrapes private information. The system remains fully usable without sales
inputs, but it cannot know unseen sales or automatically identify a verified
winning paid treatment. Optional redacted screenshots enable that feedback.

### Weekly and cumulative measurements
The existing private `sales/latest.json` remains the only input to the
seven-complete-calendar-day allocation rule. Keep unverified values null.
The optional **private** `sales/link-snapshots.json` accepts an owner-verified
complete inventory at each capture (not a calendar-date filter). Use a stable
opaque link ID for each tracking link, matching source, product and offer
at both captures. Never put customer data, screenshots, URLs with secret
tokens or raw private records in the public repository. For a known
one-to-one post relationship only, provide the schedule ID and
`schedule_id_verified: true`; otherwise omit them. A shared link has no
per-post/format attribution. Do not call store sales Threads sales. A free
download is not an order and CTA views are not clicks.

Illustrative schema only (fictional example, never paste as real data):

```json
{
  "schema_version": 1,
  "snapshots": [
    {
      "captured_at": "2027-01-01T08:00:00+05:30",
      "source": "threads",
      "verified_from_user_screenshot": true,
      "complete_link_inventory": true,
      "links": [
        {
          "link_id": "stable-opaque-id",
          "product": "ai",
          "offer": "paid",
          "clicks": 18,
          "paid_orders": null,
          "revenue_usd": null,
          "free_downloads": null
        }
      ]
    }
  ]
}
```

A baseline alone is not a weekly count. The optimizer compares two complete
inventories 6–8 days apart, with the latest no older than 8 days; unknown
fields stay null. Changed inventories, reset counters, refunds or impossible
interval orders are not silently treated as zero. A newly created link needs
its own verified baseline before comparison. Capture interval metrics never
replace exact calendar-week sales. For attribution by format, a verified
one-to-one mapping to a published scheduled post is required, with sufficient
paid clicks and orders in both formats. A test may remain inconclusive.
The private optimizer report contains diagnostic summaries, not raw link IDs.

## Tests
`python system_selftest.py` checks the original functionality and new
conversion tests with synthetic inputs; no external access or real publishing.
`python conversion_selftest.py` additionally tests append-only schedules,
missing/zero sales, per-link deltas, verified format evidence, counter reset,
unverified data, URL safety, blocked links and public-page fixtures.

Routine operation is independent of ChatGPT Plus. Free availability and API
permissions remain platform-dependent. There are no sales guarantees.
