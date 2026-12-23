# Urban Mobility Intelligence Platform

**How many trips does London's bike-sharing system lose at empty stations, where and when, and what would help?**

An end-to-end project on live data from Transport for London (TfL): a collector in the cloud, a SQL database, an analysis of the lost trips, a live forecast, a refill plan that is tested on days it has not seen, an interactive page, and an AI assistant that is built but not yet run with a live model.

**[Open the interactive page](https://antonbjerke.github.io/urban-mobility-intelligence/)**. Nothing to install.

> **Ongoing project:** I am working on this during my holiday in December 2026, and it is updated as I go.
>
> **Status:** the collector has run since 19 November 2026. The results below come from 6,608 snapshots of every station, 28 November to 20 December 2026.

![Map of London. Every circle is a station, and bigger circles lose more trips](docs/page_map.png)

---

## The answer

**Empty stations cost about 4,100 trips a week. That is 1 in 38 trips, worth about £4,400.**

Nobody can see what a customer does at an empty station, so this is a middle estimate. If everyone walks up to 300 metres to another bike it is 1,700 trips, and if everyone gives up it is 8,700. My own measurement of [what customers do](#do-customers-go-on-to-the-next-station) points to about 5,100.

What it means for the operations manager:

1. **Point customers to the nearest bike.** For 57% of the lost trips there is one within 300 metres in a straight line. Roughly 4 in 10 customers already go on by themselves. If one in ten of the others walks there too, that is about 240 trips a week, worth about £250. So it has to be cheap: the app, or a printed sign. Start at Waterloo Station 3, Imperial College and River Street.
2. **Keep today's van rounds.** TfL's vans save at least 240 trips a weekday. I played the collected weeks again with two other ways to choose their stops, and neither did clearly better. [How it was tested](#what-tfls-own-vans-do-today)
3. **Do not buy more vans for this.** The best extra van wins back about 12 trips in a six-hour shift, or £2 an hour in fares. Even if every customer gives up at an empty station, and the plan is made for that, it is about £5 an hour. A driver costs about £20.
4. **Test it in the app first.** Show the nearest bike to a random half of the customers who open an empty station in the app, and count how many in each half hire a bike within ten minutes. About 1,200 customers in each half are enough. A trial with signs on the street would need [more than 240 stations for twelve weeks](reference/customers.md#how-large-must-a-trial-be).

| What the data shows | What it means for operations |
|---|---|
| The 20 worst stations stand for only 12% of the loss. Half of it is spread over 146 stations | Fixing a short list of stations is not enough. What is done has to be cheap enough for hundreds of them |
| 24% of the lost trips are on weekdays between 08:00 and 10:00 | Bikes have to be in place before 08:00 |
| On weekdays, 31% of the lost trips before noon are in the centre, and 67% after 18:00 | Stations outside the centre need bikes for the way in, the centre for the way home |
| Exhibition Road, Knightsbridge loses 39 trips a week. It fills up on weekday mornings, and vans take bikes away (about 37 a day in 2025). Between 19:00 and 20:00 it is empty 41% of the time | If a van is free at about 17:00, ten bikes here cover about half of the customers who meet an empty station later that day. Earlier helps less: at 14:00 there is not room for ten more |
| Westminster loses the most trips (990 a week), Hammersmith and Fulham the largest share of its own trips (4.8%) | A ranking in trips and a ranking in percent point at different areas, so the page shows both |
| Waterloo Station 3 is empty 8% of the day, but 12% of its customers find it empty | Follow up on customers, not on hours. A busy station can look fine on the clock and still fail in the rush hour |
| About 8,500 returns a week meet a full station | As common as meeting an empty one. The trip is not lost, but the customer has to ride on |

These are estimates, not measured losses. See [how sure is this?](#how-sure-is-this)

---

## The business problem

London's Santander Cycles scheme has around 800 docking stations. Two situations cost trips every day:

- **Empty station:** a customer wants to start a trip, but there is no bike.
- **Full station:** a customer wants to end a trip, but there is no free dock. The customer has to ride elsewhere, and is less likely to ride again.

The operations team moves bikes between stations by van, but needs to know **where** and **when** it matters most.

---

## How the loss is estimated

```
lost trips = share of the hour the station was empty
           x trips that normally start there in that hour
           x share of the customers who give up
```

The last line is the hard one. A [study of bike hire in Paris](https://doi.org/10.1287/mnsc.2019.3407) found that every metre to a station makes 0.194% of the customers stay away. With the next bike 200 metres away that is 39%, and from 515 metres it is everyone. For every moment a station was empty, the SQL finds the nearest station that had a bike at that moment.

The study did not measure the walk on from an empty station, and one of its authors [does not believe that people do it](https://news.cornell.edu/node/317436). He says that it is "very unlikely". So I measured it in the collected data, and roughly 4 in 10 do, see [below](#do-customers-go-on-to-the-next-station).

**What a trip is worth.** TfL earned £9.6 million on 9.0 million hires in 2025/26 ([annual report](https://content.tfl.gov.uk/annual-report-2026.pdf), pages 141 and 14), about £1.07 per trip. A single ride costs £1.65, but [about 80% of the hires](https://content.tfl.gov.uk/travel-in-london-2025-active-travel-trends-acc.pdf) are by members who have already paid. So £1.07 is an average: a member's lost trip costs nothing that day, but members who often find empty stations may stop paying. The first version of this project used the prices for single rides, also on e-bikes, which made the value twice as high. Comparing with TfL's accounts showed the mistake.

---

## How sure is this?

| If this assumption changes | Lost trips a week |
|---|---|
| As published | 4,100 |
| Customers go on as often as in our own data (43% instead of 55%) | 5,113 |
| Customers give up less easily, the low end of the study (0.1247% per metre) | 2,663 |
| Customers give up more easily, the high end of the study (0.2633% per metre) | 5,380 |
| If other days had been collected (95% of 5,000 random draws) | 3,553 to 4,664 |
| The first nine days are included | 4,150 |
| The first weekend is left out as well | 4,119 |

- **Demand is from one year earlier** (16 November to 15 December 2025), because TfL publishes journeys with several months of delay. There are about as many customers now: `src/check_giving_up.py` finds 99% of last year's in the collected data. In the weekday rush hours it is about 95%. Trips that were already lost in 2025 are missing, which makes the estimate too low.
- **Docked bikes are assumed to work.** The API does not say whether a bike is broken.
- **Six stations have no journeys from last year.** Their loss is shown as unknown, not as zero, and they are not in the total.
- **December is a quiet month.** The number says nothing about summer.
- **Full stations are counted, not priced,** because the trip is not lost: the customer rides on to another station.
- **The first nine days are left out.** They had gaps while the collector moved between servers, and a Tube strike on 26 and 27 November.

### Do customers go on to the next station?

The middle estimate rests on a study from another city, so I asked the collected data the same question (`src/check_giving_up.py`). When a station runs out, the stations within walking distance start to lend out more bikes than normal, the closest ones most. Stations too far away to walk to do not. So some of the customers go on: **about 43%** (95% interval 33 to 52%).

It is not just that the area is busy. When a station loses bikes just as fast but does not run out, the stations around lend out only 4% more.

The middle estimate assumes 55%, so the true loss is probably higher than 4,100: with 43% it is about 5,100 trips a week (4,300 to 6,000). One weakness: only the moments when no other station nearby was empty can be used, and that is 15% of the customers.

[How it was measured, why the Paris rate is still used, and what I changed on the way](reference/customers.md)

### Does the refill plan hold on days it has not seen?

A plan always looks good on the days it was made from. `src/check_plan.py` therefore hides one week at a time, makes a plan from the other weeks, and drives it on the hidden days with the bikes that were really at the stations. Trips that may be lost where the bikes were taken are subtracted.

| Two vans, all of London, trips per day | Promised by the plans in the test | Won back on the hidden days |
|---|---|---|
| Weekday 05:00 to 11:00 | 39 | 18 |
| Weekday 11:00 to 17:00 | 18 | 5 |
| Weekday 17:00 to 23:00 | 19 | 6 |
| Weekend, any of the three shifts | 0 to 5 | nothing |

So the page shows the tested number, not the promise. The plans in the test are made from fewer days than the plan on the page, so they promise a little more. One setting, at most 3 km between two stops, was chosen after looking at this test, so the result may be a little too good. In the other direction, a refill is only counted for three hours. The test shows whether the bikes would have been in the right place. It cannot show whether the customers would have come: only a trial on the street can. Each shift is planned on its own, so the shifts cannot be added up.

### Do the customers come when a station is refilled?

Everything here assumes that a refilled station gets its normal customers. TfL's own vans test that every day. After a van had filled an empty station, 2,641 bikes were taken there in the next three hours. On other days at the same stations and hours it was 2,485. That is 106% (95% interval 94 to 117%), so the customers probably do come. Only a trial on the street can settle it.

---

## What TfL's own vans do today

TfL's feed does not say where the vans are, but a van moves many bikes at once. A group of friends can do that too, so `sql/05_van_stops.sql` asks last year's journeys, which have customers in them but no vans: how many bikes have customers taken or returned here in five minutes, at most? When a station gets or loses at least five bikes in five minutes, and more than that record, it is counted as a van.

The result fits TfL's journey files, where a bike that ends one trip at A and starts the next at B was carried there. They show about 1,000 bikes a weekday in 2025, and mostly at the same stations (correlation 0.80). About 6 of the 80 stops are probably groups of customers after all. Only 660 collected bikes a weekday are found. The rest are probably collected a few at a time, which looks like customers.

On an average weekday the vans drop off 970 bikes at 80 stops. 49% of the bikes were needed within a day: without them, customers would have found the station empty. 14% of the stops were at a station that already had ten bikes.

Could they do better? `src/van_stops.py` plays the collected weeks again, five minutes at a time, and lets the vans do something else. A bike that is not left at a station is missing there until a customer or a van would have noticed:

| What if the vans | Stops that move | Extra driving | Trips a weekday, compared with today |
|---|---|---|---|
| stayed at home | all of them | | at least 240 fewer |
| left no bikes where there are ten, and drove on to the station within 2 km where the forecast says they help most | 11 of 80 | 15 km | 1 to 12 more |
| followed the forecast at every stop | 70 of 80 | 91 km | 7 to 59 fewer |

There are two numbers because nobody knows if customers who found a full station would have come back when there was room. And it says "at least" because the replay looks at one station at a time. It does not see that a customer who walks on takes a bike from the next station, or that a trip that is never made never brings a bike to its end. Both make a London without vans worse.

![What the vans do today, and what would happen if they did something else](docs/page_vans.png)

Neither of the two other ways did clearly better, so my advice is to leave the rounds alone. The first version of this test said the opposite: 43 more trips a weekday, if the vans left no bikes where there were ten. It was wrong in two ways. Groups of customers were counted as vans, and the bikes that were missing afterwards came back for free. When that was fixed, the gain was almost gone.

Do the vans pay for themselves? This data cannot settle that. The trips they save are worth at least £250 a weekday in fares, but full stations, and members who would leave a scheme with empty stations, are not priced here.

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

From the log on the server:

```
2026-12-09 17:57 UTC | NET ERR | connection lost | not saved
2026-12-22 17:01 UTC | OK | age 1.2 min | 797 stations | 8786 bikes | 17 empty | 19 full | 0 skipped
2026-12-22 17:06 UTC | OK | age 0.8 min | 797 stations | 8780 bikes | 18 empty | 24 full | 0 skipped
```

The collector is built to run unattended: network errors, API errors and unexpected exceptions are logged and the next run continues, so one failure never stops the collection. Between 26 November and 22 December three snapshots out of more than 7,600 are missing. One was a network error. One was read while TfL was updating the feed: 30 stations had no values and one had two sets of them, so the build rejected the file. And one was lost when a heavy analysis used all the memory on the same small server. The analysis now runs on a copy of the data on another computer.

### Database (`src/build_database.py` and `sql/`)

Python decides which files are new. SQL does the rest, in four files that run in order. A fifth finds the van stops:

| File | What it does |
|---|---|
| `01_schema.sql` | Creates the tables that are kept: `stations` (one row per station) and `station_status` (one row per station and snapshot) |
| `02_load_snapshots.sql` | Reads the compressed JSON snapshots into clean tables |
| `03_load_trips.sql` | Reads TfL's journey files and works out which station each journey belongs to today |
| `04_summary.sql` | Calculates lost trips, rankings, spare bikes and the refill list |
| `05_van_stops.sql` | Finds the stops of TfL's own vans, and how many of their bikes were needed |

Snapshots that are already loaded are skipped, and damaged ones are reported and tried again next time. Everything else is rebuilt, so running it twice gives the same result. `src/boroughs.py` works out which borough a station is in from its coordinates.

### Best way to refill (`src/refill_plan.py`)

Turns the analysis into a schedule: for every shift, where each van picks up bikes, where it leaves them and when. The planner always asks which next stop wins back the most trips per minute.

- It looks at every collected day, not at an average day. Ten bikes help on a day when ten customers are turned away, and do nothing on a day when the station has bikes anyway
- Bikes are only taken where they stood unused for the rest of the day, on at least four days out of five
- It always takes the best next stop. That gives a good plan in seconds, not a proven best one
- Stations are counted one by one, although a refill also helps the stations next to it
- Driving speed, time per stop and van size are assumptions at the top of the file

### Live forecast (`src/forecast.py`)

Reads TfL's feed and tells which stations will be empty in an hour, how many customers will find them empty in the next three hours, and how many bikes to bring.

It works backwards from the end, one small step at a time, and banks price options with the same idea. At the end the answer is known: a station with no bikes is empty. One step earlier, the answer is the average of what can happen in that step: a customer takes a bike, a bike is returned, or nothing happens. How often that happens comes from last year's journeys, so nothing is trained.

`src/check_forecast.py` tests it on every hour of the collected weeks:

- **Can the chance be trusted?** Not at first. Stations that still had bikes ran out only about 0.7 times as often as calculated. The vans are not the reason: it is the same where no van came. The calculation uses an average day, and a station that still has bikes is often having a quieter day than that. So the forecast multiplies by 0.7. With one week hidden at a time, the number was 0.66 to 0.71. Now, when it says 25%, 25% of the stations run out, when it says 44%, 42%, and when it says 54%, 47%
- **Does it see new empty stations coming?** With a warning at 20% it finds 44% of them, and 30% of the warnings are right. Assuming that nothing changes finds none
- **Does it help a van?** A list of 20 stations to drive to catches 24% of the trips that are lost in the hours after, on weekdays. The busiest of those that are empty right now catch 16%, and a perfect list 41%. A simple sum, the customers of a normal day minus returned bikes minus the bikes that are there, catches 22%. So most of the value is in the data, not in the method
- **Is machine learning better?** Hardly. The average squared error in the last week was 0.0278 for a model trained on the weeks before (gradient boosting), 0.0285 for the forecast and 0.0412 for assuming that nothing changes. I use the one that can be explained

It knows weekdays and weekends, but not holidays or the weather. In the last days before Christmas there were fewer customers, and it warned too often.

### Interactive page (`docs/`)

A page anyone can click through without installing anything: the map hour by hour, the live forecast, the vans, the areas, every single station, and a what-if view. It is plain HTML and JavaScript that reads JSON files written by `src/build_site.py`. The forecast runs in the visitor's browser (`docs/forecast.js`), and a test checks that it gives the same answers as the one in Python.

![The live forecast: which stations are empty, and where to bring bikes first](docs/page_right_now.png)

*An ordinary weekday morning, Wednesday 16 December at 07:30. The forecast said that about 50 stations would be empty an hour later, and it was 46. Of the ten stations in the list, seven still had bikes, and six of those ran out within three hours. On all 15 weekday mornings the number of empty stations was wrong by 7 on average, against 15 for assuming that nothing changes.*

![Refill plan: a timed route for each van, and what it won back on days it had not seen](docs/page_refill_plan.png)

### Dashboard (`dashboard/app.py`)

A small Streamlit app for people who are not technical, and the home of the AI assistant:

- **Overview** (operations): how many trips are lost, which five stations to refill first, and when
- **My area** (borough leads): what the area loses and which stations stand for most of it
- **My station** (station managers): how much the station loses, and at which hours
- **Ask a question:** plain English in, plain English out

![Dashboard for a station manager: trips lost hour by hour](docs/dashboard_station.png)

### AI assistant (`src/ask.py`)

**Not yet run with the live model.** It has been built and tested with a stand-in that returns fixed answers.

It turns a question in plain English into SQL, runs it, and explains the result in one or two plain sentences. Two checks stand between the model and the user:

- **The SQL is checked before it runs.** Only a single `SELECT` from five known tables is accepted, on a read-only connection with no access to files or the internet, limited memory, a row limit and a time limit.
- **The sentence is checked against the result.** If it contains a number, station or area that is not in the result, or gives one station another station's number, it is thrown away and only the table is shown.

It can still misread a question, so the table is always shown, and the SQL can be opened under it. There is an exam: `src/check_assistant.py` asks 20 questions with known answers, including false claims and questions the data cannot answer.

---

## Data quality findings

The live data had problems. Each one changed how the project is built.

### 1. A frozen feed during TfL's platform migration

On 16 November 2026, in a test run before the collector went live, the pipeline reported that **all 792 stations were empty**, during London's morning rush hour. Instead of reporting that result, I investigated:

- Total bikes across London summed to **zero**, and stations showed 0 bikes *and* 0 free docks, which no open station does
- The `modified` timestamps showed the data had not updated for about **three days**
- The cause was a planned closure: the scheme was [closed from the evening of 13 November to the evening of 17 November](https://www.ianvisits.co.uk/articles/tfl-cycle-hire-scheme-to-close-for-five-days-next-month-93412/) for a complete system upgrade

**What I changed:** the pipeline now checks the HTTP status and data freshness before saving anything. If the newest update anywhere is more than 60 minutes old, nothing is saved. The analysis has a second guard: 0 bikes and 0 free docks counts as out of service, not as empty.

### 2. Measuring freshness on the whole feed, not one station

My first freshness check looked at a single station. But `modified` only changes when that station's own values change, so a quiet station made a live feed look stale. The check now uses the **most recent update across all stations**: *"when did the feed last update anywhere?"*

### 3. Defining a "full" station from the customer's point of view

Some docks are broken: they hold no bike and cannot accept one. So a station can be full for the customer even when the number of bikes is lower than the number of docks.

| Definition of "full" | Full stations on average, 28 Nov to 20 Dec 2026 |
|---|---|
| bikes = docks | 3.2 |
| no empty docks | **35.4** |

The simple definition misses **9 out of 10** stations where customers cannot return a bike. The pipeline uses the customer definition.

### 4. The number of stations changes

The feed contained 792 stations before the migration, 784 on 17 November and 800 on 18 November 2026. The pipeline never assumes a fixed station count, and seven stations that were not in the last snapshot of the period are left out of the results. Two of them came back the day after.

Other stations close for a while and come back. Aintree Street in Fulham was closed from 30 November to 16 December, and then stood empty for more than nine hours on its first full day back. The shares were calculated on the hours when a station was open, so two weekdays made it number one in London. Now the time when a station is closed counts as time without loss, and `src/check_data.py` shows on how many days each of the top stations was empty.

### 5. Old numbers and old names in the journey files

- Some stations got a **new number** in the migration, so journeys are matched on number first and on name second. 99.4% of the journeys find their station.
- Two old numbers were **given to new stations** in another part of London. A number therefore only counts if the area in the name is the same.
- Six stations were **closed for part of the 2025 period**. Their demand is an average over the days they were open.

### 6. Checking the database against the collector's own log

`src/check_data.py` prints what a person should look at before trusting the results: missing days, stations that look closed rather than empty, and the loss on every single day. The collector's log and the database were built by different code, so they were also compared once by hand: for 1 to 19 December, both give an average of 56.65 empty stations over 5,460 snapshots.

---

## Design decisions

| Decision | Reason |
|---|---|
| **Save raw data before cleaning** | If a cleaning rule turns out to be wrong, the full history can be reprocessed. This has already paid off: coordinates and e-bike counts were saved before they were needed. |
| **gzip-compressed snapshots** | Each snapshot shrinks from 2.3 MB to 84 kB (about 96% less) with no data loss. |
| **Collect every 5 minutes** | Lost trips depend on *how long* stations stay empty. 15-minute intervals would miss short outages during rush hour. |
| **UTC timestamps in file names** | Same time zone as the TfL API; files sort chronologically by name. The SQL converts to London time, which the journey files use. |
| **Freshness threshold as a named constant** | `MAX_DATA_AGE_MINUTES` is set once at the top of the script and is easy to adjust. |
| **Trips first, pounds second** | A lost trip is a lost trip. What it is worth depends on who pays, and most customers are members. |
| **Three answers instead of one** | The page always shows what the number would be if every customer walked up to 300 metres or gave up, so nobody mistakes an estimate for a measurement. |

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
  Summary layer  lost trips per station, hour and day
        │
        ├──▶ Refill plan ──▶ Test on hidden weeks
        ├──▶ TfL's van stops ──▶ What if they did something else?
        ├──▶ Forecast ◀── TfL BikePoint API, right now
        │
        ├──▶ Interactive page (docs/)
        └──▶ Dashboard (Streamlit) with AI assistant (question to SQL)
```

---

## Roadmap

- [x] Live collector for the BikePoint API with error handling and freshness checks
- [x] Compressed raw snapshots, collected every 5 minutes
- [x] Run the collector in the cloud instead of on a laptop
- [x] Load snapshots into a SQL database (fact table of station status over time, station dimension table)
- [x] Add TfL historical journey data as a `Trips` fact table
- [x] Analytics: how long stations stay empty or full, by station and time of day
- [x] Estimate of lost trips and what they are worth, ranked list of stations
- [x] Refill plan with a timed route for each van, tested on hidden weeks
- [x] Dashboard with views for station managers, borough managers and operations
- [x] Interactive page that works without installation
- [x] AI assistant: ask questions in plain English, answered with SQL on the data (tested with a stand-in model)
- [x] The stops of TfL's own vans, compared with other ways to choose them
- [x] Forecast from live data: which stations will be empty in an hour
- [ ] Run the assistant's exam with the live model
- [ ] Teach the forecast about holidays and weather

---

## Running it

Requires Python 3.12 or newer. Run everything from the project root.

```bash
git clone https://github.com/Antonbjerke/urban-mobility-intelligence.git
cd urban-mobility-intelligence
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### Look at the results

The results are in the repository (`docs/data/` and `data/summary.duckdb`), so nothing has to be built first.

```bash
streamlit run dashboard/app.py       # the dashboard
python -m http.server -d docs        # the interactive page: open http://localhost:8000
python src/forecast.py               # where are bikes needed right now?
```

### Try the pipeline with demo data

The collected snapshots are too large for the repository. The demo has real stations and real journeys, but **simulated bike availability**, and the dashboard says so. It takes about 7 minutes and 560 MB of disk space.

```bash
python src/download_trips.py
python tools/make_demo_data.py
python src/build_database.py --demo
streamlit run dashboard/app.py -- data/demo.duckdb
```

### Collect your own data

```bash
python src/collector.py              # collects until stopped with Ctrl + C
```

Then set `ANALYSIS_FROM` and `ANALYSIS_TO` in `src/config.py` to the days you have collected, and run:

```bash
python src/download_trips.py
python src/build_database.py         # raw files -> tables -> refill plan
python src/check_data.py             # what to look at before trusting the results
python src/check_plan.py             # test the plan on hidden weeks (needs at least two weeks)
python src/check_giving_up.py        # do customers go on to the next station?
python src/van_stops.py              # what do TfL's vans do today, and could they do better?
python src/check_forecast.py         # test the forecast on every collected hour
python src/build_site.py             # write the data files for the page
python src/export_summary.py         # copy the results to a small database for the dashboard
```

### The AI assistant

It runs inside the dashboard and needs an API key from Anthropic in the environment: `export ANTHROPIC_API_KEY=...` The key is never saved. `python src/check_assistant.py` runs the exam.

### Tests

```bash
pip install pytest
python -m pytest
```

The tests build a tiny database where every expected number can be worked out by hand. They run on GitHub after every push.

### Running the collector in the cloud

The collector runs around the clock on a Google Cloud e2-micro, a very small server (1 GB of memory). It runs as a systemd service: Linux starts it at boot and restarts it if it crashes. The service definition is in `deploy/collector.service` (change the user name and paths to match the server).

The database is built on the same small server with `python src/build_database.py --low-memory`, and copied to a computer with more memory for the tests. The small database from `src/export_summary.py` is about 6 MB, and that is all the dashboard and the forecast need.

---

## Assumptions

Most of them are in `src/config.py` and at the top of `src/refill_plan.py`.

- **Income per trip:** £1.07, TfL's cycle hire income divided by the number of hires in 2025/26.
- **Customers who give up:** 0.194% per metre to the nearest bike in a straight line (the study gives a margin of 0.069), measured in Paris.
- **Vans:** 20 bikes, 15 km/h on average, at most 3 km between two stops, 3 minutes per stop and 30 seconds per bike. A refill is counted for three hours.
- **Today's vans:** ten bikes are enough, and a van drives on at most 2 km. These are at the top of `src/van_stops.py`.
- **Driver:** about £20 an hour, which is the London Living Wage (£15.45) plus tax, pension and holiday. The van itself is not included.
- **Zones:** central is within 3.5 km of Charing Cross, inner within 6 km, outer beyond that.
- **Gaps in the collection** are left out, not guessed: a snapshot never counts for more than 10 minutes. Time when a station is closed counts as time without loss.

---

## Data source

- Powered by [TfL Open Data](https://api.tfl.gov.uk/). Contains OS data © Crown copyright and database rights 2016 and Geomni UK Map data © and database rights 2019.
- Borough borders: see [reference/README.md](reference/README.md), Open Government Licence v3.0.
- The map on the page is drawn with [d3](https://d3js.org), included in `docs/` with its licence.

---

## Author

**Anton Bjerke**, Information Systems student at Linköping University. Not affiliated with TfL or Santander.
