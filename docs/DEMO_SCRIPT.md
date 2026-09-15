# Fiverr demo video — 45–60 second script

Design document section 18. Everything below runs against
`books.toscrape.com`, a site published specifically for scraping practice, so
the demo is safe to record and re-record.

## Before you record

```bash
docker compose up --build -d
```

- Wait for `http://localhost:8000/health` to report `"status": "ok"`.
- Run one throwaway job first so the browser image is warm and the history page
  is not empty.
- Record at 1920×1080. Zoom the browser to ~125% — Fiverr plays small, and
  unreadable text is the most common reason a demo does not convert.
- Use the light theme if your thumbnail needs to pop; dark reads better in-page.

## Shot list

| # | Time | On screen | Voiceover / caption |
|---|---|---|---|
| 1 | 0:00–0:05 | Dashboard at `localhost:3000`, header visible | **"Automated Web Data Extraction."** |
| 2 | 0:05–0:12 | Click the **Demo: Book catalogue** template; URL auto-fills | "Pick a template, or paste any URL." |
| 3 | 0:12–0:20 | Click **Auto-detect fields** → fields populate | **"It finds the fields for you — no CSS needed."** |
| 4 | 0:20–0:28 | Click **Preview 5 records** → sample table appears | "Preview before you run. Prices, ratings and links already cleaned." |
| 5 | 0:28–0:33 | Set *Maximum pages* to 5, click **Start scraping job** | "Start the job." |
| 6 | 0:33–0:42 | Live progress bar, counters, activity timeline ticking | **"Live progress — pages, records, duplicates removed."** |
| 7 | 0:42–0:48 | Results table + the 100/100 quality score | "A quality score on every run." |
| 8 | 0:48–0:54 | Click **Excel**, show the downloaded file open in Excel | **"Export to Excel, CSV or JSON."** |
| 9 | 0:54–0:58 | History page with the completed job | "Every job saved in history." |
| 10 | 0:58–1:00 | Close on the header | **"Turn websites into structured data — Python Web Scraping & Data Extraction."** |

## What to emphasise

The three moments that differentiate this from every other scraping gig on the
platform — make sure each gets a clear beat:

1. **Auto-detect** (shot 3) — the buyer does not need to know CSS.
2. **Preview** (shot 4) — they see the data before paying for a run.
3. **Quality score** (shot 7) — they can tell whether the delivery is good.

## Recording notes

- Let the timeline in shot 6 actually tick. Real progress is more convincing
  than a cut, and five pages takes about eight seconds with the default delay.
- Show the *real* downloaded `.xlsx` opening. A screenshot of a table is
  forgettable; a spreadsheet appearing in Excel is not.
- Do not speed up the video. Buyers read "sped up" as "slow in reality".
- Keep the footer compliance line visible in at least one shot — it signals that
  you work professionally, which is what a serious buyer is actually screening
  for.

## Gig description snippet

> I build **production-grade web scrapers in Python** — not throwaway scripts.
> You get a FastAPI service that extracts, cleans, validates and de-duplicates
> data from any permitted public website, exports to CSV / Excel / JSON, and
> ships in Docker with tests and documentation.
>
> Includes automatic field detection, live job progress, a data-quality report
> on every run, and selector-drift alerts so you know when a site changes before
> your data quietly goes empty.
>
> I only scrape publicly accessible sites where automated access is permitted.
> No CAPTCHA bypass, no login walls, no anti-bot evasion.

That last paragraph is not a disclaimer to bury — it filters out the buyers who
would have left a one-star review when you declined to bypass a paywall, and it
reassures the ones with real budgets.
