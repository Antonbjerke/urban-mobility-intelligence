# Urban Mobility Intelligence Platform

**Where and when does London's bike-sharing system lose revenue to empty and full stations, and where should the operations team move bikes first?**

This project builds an end-to-end data pipeline on live data from Transport for London (TfL) to answer that question with numbers a manager can act on.

> **Ongoing project:** I am working on this during my holiday in December 2026, and it is updated as I go.
>
> **Status:** the collector has run since 19 November 2026. The database, the analysis, the dashboard and the AI assistant are built, with automated tests. The [first results](#first-results) are based on 8,999 snapshots collected up to 20 December.

---

## The business problem

London's Santander Cycles scheme has around 800 docking stations. Two situations cost money every day:

- **Empty station:** a customer wants to start a trip, but there is no bike. The trip, and the revenue, is lost.
- **Full station:** a customer wants to end a trip, but there is no free dock. The customer has to ride elsewhere, and is less likely to ride again.

The operations team moves bikes between stations by van, but needs to know **where** and **when** it matters most. This project aims to:

1. Identify which stations are empty or full, and for how long
2. Estimate the lost trips and lost revenue
3. Produce a ranked list of stations that need attention, by time of day

---

## First results

![Refill plan: a timed route for each van, with a map and what every stop wins back](docs/page_refill_plan.png)

Based on 8,999 snapshots of every station from 19 November to 20 December 2026 (97.9% of the time covered) and 669,429 TfL journeys from about the same weeks one year earlier (16 November to 15 December 2025).

**Empty stations cost an estimated £5,000 to £19,000 a week.** The high figure is 5.7% of normal weekly revenue at single-ride prices, or about 9,000 lost trips. Another 8,700 returns a week meet a full station. On average, 57 stations are empty and 37 are full at any moment.

| What the data shows | What it means for operations |
|---|---|
| The 20 worst stations stand for only 12% of the loss | The problem is spread out. Fixing a short list of stations is not enough, so vans need a list by time of day. |
| Central stations are empty at night (18% of the time at 2 am), outer stations in the late morning (17% at 11 am) | This fits commuters riding in each morning and out each evening. Central and outer stations need vans at different times, so one schedule for the whole city does not fit. |
| Only 7 stations lose more than £10 per weekday during their worst three hours | Lost fares alone are unlikely to pay for a van trip to one station, so stops need to be combined. Van costs are not in the data. |
| The best route for one van wins back up to £112 on a weekday evening, about £19 per hour | Refilling pays only if a van and driver cost less than that. The second van wins back less, the third less again. |
| Waterloo Station 3 loses most if customers give up (£294 a week), but almost nothing if they walk | Another station within 300 m nearly always had a bike. Showing customers the way there may be cheaper than a van. |
| Exhibition Road, Knightsbridge loses £103 to £173 a week and is empty 8.6 hours a day | The loss is high under both assumptions, so this is a safer place to start. |
| Westminster loses the most money (£4,900 a week), Hammersmith and Fulham the largest share (9.1% of revenue) | A borough ranking looks different in pounds and in percent, so the dashboard shows both. |

These are estimates, not measured losses. See [how lost revenue is estimated](#how-lost-revenue-is-estimated).

---

## What is built so far

### Live data collector (`src/collector.py`)

A Python script that collects the status of every station from the [TfL BikePoint API](https://api.tfl.gov.uk/BikePoint) every 5 minutes and stores the history that the API itself does not keep.

Each collection run:

1. **Fetches** all stations from the API, with a request timeout
2. **Checks the HTTP status code** and skips the run if the API is not responding correctly
3. **Checks data freshness** using the most recent `modified` timestamp across all stations, and skips the run if the feed is stale
4. **Saves the raw response** as a gzip-compressed JSON snapshot with a UTC timestamp in the file name
5. **Cleans and validates** each station (numbers converted from text, impossible values skipped and counted)
6. **Writes one log line** summarising the run

Example log output:

```
2026-11-19 03:56 UTC | OK      | age 2.2 min | 800 stations | 9133 bikes | 24 empty | 71 full | 0 skipped
2026-11-19 04:05 UTC | NET ERR | ConnectionError | not saved
2026-11-19 04:10 UTC | STALE   | age 74.2 min | not saved
```

The collector is built to run unattended: network errors, API errors and unexpected exceptions are logged and the next run continues, so one failure never stops the collection.

### Database (`src/build_database.py` and `sql/`)

Python decides which files are new. SQL does the rest, in four files that run in order:

| File | What it does |
|---|---|
| `01_schema.sql` | Creates the tables: `stations` (dimension), `station_status` and `trips` (facts) |
| `02_load_snapshots.sql` | Reads the compressed JSON snapshots into clean tables |
| `03_load_trips.sql` | Reads TfL's journey files, matches stations and sets a price per trip |
| `04_summary.sql` | Calculates lost trips, lost revenue, rankings and the van list |

The build is incremental: files already loaded are skipped, and running it twice changes nothing.

### Best way to refill (`src/refill_plan.py`)

Turns the analysis into a schedule: for every shift, where each van picks up bikes, where it leaves them and when. The planner always asks which next round wins back the most money per minute.

- Bikes are only taken from stations that are often full at that time and do not need them in the next three hours
- A station that runs empty on every third day needs three times as many bikes as the average suggests, and the plan accounts for that
- It is a greedy method: a good plan in seconds, not a proven optimum
- Driving speed, time per stop and van size are assumptions at the top of the file

### Interactive page (`docs/`)

A page anyone can click through without installing anything: the map hour by hour, the refill plan, areas, every single station, and a what-if view. It is plain HTML and JavaScript that reads JSON files written by `src/build_site.py`.

### Dashboard (`dashboard/app.py`)

Made for people who are not technical. Every page answers one question in one sentence first, and tables and method are folded away for those who want them:

- **Overview** (operations): what it costs, which five stations to refill first, and when
- **My area** (borough leads): what the area loses and which stations stand for most of it
- **My station** (station managers): how much the station loses, and at which hours
- **Ask a question:** plain English in, plain English out

![Dashboard for a station manager: trips lost hour by hour](docs/dashboard_station.png)

### AI assistant (`src/ask.py`)

Turns a question in plain English into SQL, runs it, and explains the result in one or two plain sentences.

- **It cannot make up a figure.** The numbers come from the database. If the sentence contains a number that is not in the result, the sentence is thrown away and only the table is shown.
- **Generated SQL is never trusted.** Only a single `SELECT` is accepted, and it runs on a read-only connection with no access to files or the internet, a row limit and a time limit.
- **The SQL can always be opened** under the answer.

---

## How lost revenue is estimated

```
lost trips   = share of the hour the station was empty  x  trips that normally start there in that hour
lost revenue = the same share  x  normal revenue in that hour
```

The result is a range, because nobody knows what a customer does at an empty station:

- **High:** everyone gives up
- **Low:** everyone walks to another station within 300 m, if one of them has a bike at that moment

Known limits:

- **Demand is from one year earlier** (16 November to 15 December 2025). TfL publishes journeys with several months of delay.
- **Demand is probably too low at stations that are often empty.** The journey files only contain trips that happened, not the ones that were already lost.
- **Prices are pay as you ride.** Members pay less per trip, so the revenue figures are on the high side.
- **Full stations are counted as blocked returns**, not in pounds, because the customer has already paid.

---

## Data quality findings

Working with live data surfaced several issues that shaped the design.

### 1. A frozen feed during TfL's platform migration

On 16 November 2026 the pipeline reported that **all 792 stations were empty**, during London's morning rush hour. Instead of reporting that result, I investigated:

- Total bikes across London summed to **zero**, and stations showed 0 bikes *and* 0 free docks, which is physically impossible
- The `modified` timestamps showed the data had not updated for about **73 hours**
- TfL's website confirmed the cause: the Santander Cycles system was being upgraded, with a new app launching on 17 November 2026

**What I changed:** the pipeline now checks the HTTP status and data freshness before saving anything, so outdated data is never stored as if it were a real observation. Without these checks, the analysis would have reported large revenue losses that were really a data outage.

### 2. Measuring freshness on the whole feed, not one station

My first freshness check looked at a single station. But `modified` only changes when that station's own values change, so a quiet station made a live feed look stale. The check now uses the **most recent update across all stations**: *"when did the feed last update anywhere?"*

### 3. Defining a "full" station from the customer's point of view

Some docks are broken: they hold no bike and cannot accept one. So a station can be full for the customer even when the number of bikes is lower than the number of docks.

| Definition of "full" | Full stations (17 Nov 2026) |
|---|---|
| bikes = docks | 3 |
| no empty docks | **27** |

The naive definition missed almost **9 out of 10** stations where customers could not return a bike. The pipeline uses the customer definition.

### 4. The number of stations changes

The feed contained 792 stations before the migration, 784 on 17 November and 800 on 18 November 2026. The pipeline never assumes a fixed station count.

### 5. Checking the database against the collector's own log

`src/check_data.py` looks for problems before the results are trusted. The collector's log and the database were built by different code, so they can check each other: for 1 to 19 December, both give an average of 56.65 empty stations over 5,460 snapshots.

- **Closed stations:** a closed station looks like an empty one and would inflate the loss. No station was empty more than 12 hours a day on average, although a few stood empty for one to three days in a row.
- **One broken snapshot** out of 9,448 listed the same property twice for a station. It is skipped and reported, not guessed.


---

## Design decisions

| Decision | Reason |
|---|---|
| **Save raw data before cleaning** | If a cleaning rule turns out to be wrong, the full history can be reprocessed. Raw data also keeps fields not used yet (coordinates, e-bike counts). |
| **gzip-compressed snapshots** | Each snapshot shrinks from 2.3 MB to 84 kB (about 96% less) with no data loss. |
| **Collect every 5 minutes** | Lost revenue depends on *how long* stations stay empty. 15-minute intervals would miss short outages during rush hour. |
| **UTC timestamps in file names** | Same time zone as the TfL data; files sort chronologically by name. |
| **Freshness threshold as a named constant** | `MAX_DATA_AGE_MINUTES` is set once at the top of the script and is easy to adjust. |

---

## Architecture

```
TfL BikePoint API
        │  every 5 min
        ▼
  ┌───────────┐   status + freshness checks
  │  Collect  │──────────────────────────────▶ log
  └───────────┘
        │
        ▼
  Raw layer      data/raw/bikepoint_YYYY-MM-DD_HHMM.json.gz
        │
        ▼
  Clean layer    stations, station_status, trips  (DuckDB)
        │                                   ▲
        │                                   └── TfL journey files (CSV)
        ▼
  Summary layer  lost trips, lost revenue, van list
        │
        ▼
  Refill plan    a timed route for each van
        │
        ├──▶ Interactive page (docs/)
        └──▶ Dashboard (Streamlit) with AI assistant (text to SQL)
```

---

## Roadmap

- [x] Live collector for the BikePoint API with error handling and freshness checks
- [x] Compressed raw snapshots, collected every 5 minutes
- [x] Run the collector in the cloud instead of on a laptop
- [x] Load snapshots into a SQL database (fact table of station status over time, station dimension table)
- [x] Add TfL historical journey data as a `Trips` fact table
- [x] Analytics: how long stations stay empty or full, by station and time of day
- [x] Revenue impact: estimated lost trips and lost revenue, ranked list of stations
- [x] Dashboard with views for station managers, borough managers and operations
- [x] AI assistant: ask questions in plain English, answered with SQL on the data (built and tested with a stand-in model)
- [x] Refill plan with a timed route for each van
- [x] Interactive page that works without installation
- [ ] Test the assistant with the live model on a list of real questions
- [ ] Use live station status in the refill plan instead of averages
- [x] Run the full pipeline on the collected history and publish the first findings

---

## Running it

Requires Python 3.12 or newer. Run everything from the project root.

```bash
git clone https://github.com/Antonbjerke/urban-mobility-intelligence.git
cd urban-mobility-intelligence
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### Try it with demo data

The collected snapshots are too large for the repository. The demo has real stations and real journeys, but **simulated bike availability**, and the dashboard says so.

```bash
python src/download_trips.py
python tools/make_demo_data.py
python src/build_database.py --demo
streamlit run dashboard/app.py
```

### With collected data

```bash
python src/collector.py          # collects until stopped with Ctrl + C
python src/download_trips.py
python src/build_database.py
streamlit run dashboard/app.py
```

### The interactive page

```bash
python src/build_site.py             # writes docs/data from the database
python -m http.server -d docs        # then open http://localhost:8000
```

The AI assistant in the Streamlit dashboard needs an API key: `export ANTHROPIC_API_KEY=...`

### Tests

```bash
pip install pytest
python -m pytest
```

The tests build a tiny database where every expected number can be worked out by hand.

### Running the collector in the cloud

The collector runs 24/7 on a Google Cloud e2-micro server as a systemd service. The service definition is in `deploy/collector.service` (change the user name and paths to match the server). systemd restarts the collector automatically if it crashes or the server reboots.

The database can be built on the same small server with `python src/build_database.py --low-memory`, and `python src/export_summary.py` then writes the summary tables to a file of about 3 MB. That file is all the dashboard needs.

---

## Assumptions

- **Pricing:** £1.65 per started 30 minutes for a classic bike and £3.00 for an e-bike, [TfL's single-ride prices](https://tfl.gov.uk/how-to-pay/check-travel-costs/santander-cycles-what-you-pay), checked on 22 December 2026. All assumptions are in `src/config.py`.
- **Zones:** central is within 3.5 km of Charing Cross, inner within 6 km, outer beyond that.
- **Gaps in the collection** are left out, not guessed: a snapshot never counts for more than 10 minutes.
- **Docked bikes are assumed to be usable.** The API does not say whether a docked bike is broken.

---

## Data source

Data from [Transport for London Unified API](https://api.tfl.gov.uk/). Powered by TfL Open Data.

---

## Author

**Anton Bjerke**, Information Systems student at Linköping University.
