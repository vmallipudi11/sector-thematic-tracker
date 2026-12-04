# Sectoral & Thematic Fund Tracker

A drill-down dashboard of every open-ended Sectoral and Thematic mutual fund in India
(Regular plan, Growth option). It refreshes itself every night from AMFI, and you never
have to upload anything.

**All funds → Sectoral / Thematic → sub-category (Banking, Pharma, Infra…) → fund cards**

- Every box is the same size. AUM is printed inside each fund card.
- Box colour = **excess return over the fund's own benchmark** (1Y / 3Y / 5Y toggle).
  Blue means the fund beat its benchmark and red means it lagged. Grey with stripes means no data.
- Each card shows 1M, 3M, 6M (absolute) and 1Y, 2Y, 3Y, 5Y (CAGR) returns.
- At the category and sub-category levels, tiles show the *median* excess return
  and how many funds beat their benchmark.
- A **Table** view (sortable via the Sort menu) and a search box that covers all funds.

## Where the data comes from

| What | Source | Refresh |
|---|---|---|
| Fund list, scheme codes, AMC, plan and option | AMFI `NAVAll.txt` | daily |
| NAV history → 1M–5Y returns | mfapi.in (built on AMFI NAVs) | daily |
| Benchmark name + benchmark 1Y/3Y/5Y return | AMFI Fund Performance (via `amfipy`) | daily |
| AUM | AMFI Average AUM, scheme-wise (via `amfipy`) | quarterly |

AMFI publishes benchmark returns only for 1Y, 3Y and 5Y. That is why the colour toggle
offers only those three periods.

## One-time setup (about 10 minutes)

1. Create a new GitHub repository, for example `sector-thematic-tracker`. It can be
   private if your GitHub plan allows Pages on private repos; otherwise make it public.
2. Upload everything in this folder to it, keeping the folder structure
   (`.github/`, `docs/`, `pipeline/`, `tests/`).
3. **Settings → Pages → Build and deployment → Source: Deploy from a branch →
   Branch: `main`, folder: `/docs` → Save.**
4. **Actions tab → "Daily AMFI refresh" → Run workflow.** The first run takes 2–4 minutes.
   It replaces the sample `docs/data.json` with real data.
5. Open `https://<your-username>.github.io/sector-thematic-tracker/`.

After that, the workflow runs every night at 01:37 IST. If a run fails, GitHub emails you
and the dashboard keeps showing the last good data.

## Running it on your Mac (optional, needs Python 3.11+)

```bash
pip3 install -r requirements.txt
python3 pipeline/fetch.py              # writes docs/data.json
cd docs && python3 -m http.server 8000 # then open http://localhost:8000
```

## Fixing a fund's sub-category

Sub-categories come from name rules in `pipeline/rules.json`. The rules are checked
top to bottom and the first match wins. If AMFI labels a fund Sectoral or Thematic,
that label is used for the category. To force one fund, add a row to
`pipeline/overrides.csv`:

```
scheme_code,category,sub_category,note
120505,Thematic,Infrastructure,was showing under Energy
```

The scheme code is printed on the top-right of every fund card.

## If something looks off after the first live run

- The page shows a yellow banner if any source failed that day. The footer lists the
  match counts (e.g. `benchmark_match 241/254 funds matched`).
- `debug/performance_sample.json` and `debug/aum_sample.json` hold the first few raw
  records AMFI returned. AMFI's JSON field names are not documented, so the pipeline
  finds fields by pattern. If AMFI renames them, these files show the new names.
- `python3 -m pytest tests` checks the return maths and the parsers. The tests run on
  synthetic fixtures (`tests/make_fixtures.py`), not real funds.
