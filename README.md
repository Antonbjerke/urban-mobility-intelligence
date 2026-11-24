# Urban Mobility Intelligence Platform

**Where and when does London's bike-sharing system lose revenue to empty and full stations, and where should the operations team move bikes first?**

This project builds an end-to-end data pipeline on live data from Transport for London (TfL) to answer that question with numbers a manager can act on.

> **Status: work in progress.** Live data collection has been running since 19 November 2026. Analysis, data model and dashboard are being built on top of the collected history. See the [roadmap](#roadmap).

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
  Raw layer      data/raw/bikepoint_YYYY-MM-DD_HHMM.json.gz   (built)
        │
        ▼
  Clean layer    stations and station status over time         (in progress)
        │
        ▼
  Summary layer  KPIs, lost trips, lost revenue                (planned)
        │
        ▼
  Dashboard and AI assistant                                   (planned)
```

---

## Roadmap

- [x] Live collector for the BikePoint API with error handling and freshness checks
- [x] Compressed raw snapshots, collected every 5 minutes
- [x] Run the collector in the cloud instead of on a laptop
- [ ] Load snapshots into a SQL database (fact table of station status over time, station dimension table)
- [ ] Add TfL historical journey data as a `Trips` fact table
- [ ] Analytics: how long stations stay empty or full, by station and time of day
- [ ] Revenue impact: estimated lost trips and lost revenue, ranked list of stations
- [ ] Dashboard with views for station managers, borough managers and operations
- [ ] AI assistant: ask questions in plain English, answered with SQL on the data

---

## Running the collector

Requires Python 3.10 or newer.

```bash
git clone https://github.com/Antonbjerke/urban-mobility-intelligence.git
cd urban-mobility-intelligence
python3 -m pip install -r requirements.txt
python3 src/collector.py
```

Run it from the project root. Snapshots are saved to `data/raw/`, which is excluded from the repository. Stop with `Ctrl + C`.

---

### Running in the cloud

The collector runs 24/7 on an AWS EC2 instance (Ubuntu 24.04) as a systemd
service. The service definition is in `deploy/collector.service`. systemd
restarts the collector automatically if it crashes or the server reboots.

---

## Assumptions

- **Pricing** for revenue estimates is planned as £1.65 per started 30-minute period. This is an assumption and will be checked against TfL's published prices before any revenue figures are reported.
- **Docked bikes are assumed to be usable.** The API does not say whether a docked bike is broken.

---

## Data source

Data from [Transport for London Unified API](https://api.tfl.gov.uk/). Powered by TfL Open Data.

---

## Author

**Anton Bjerke**, Information Systems student at Linköping University.
