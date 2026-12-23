"""All assumptions and paths in one place. Change them here, then rebuild."""
import os

RAW_DIR = "data/raw"
TRIPS_DIR = "data/trips"
DATABASE = "data/bikes.duckdb"
SUMMARY_DATABASE = "data/summary.duckdb"
DEMO_DATABASE = "data/demo.duckdb"
BOROUGH_FILE = "reference/london_boroughs.geojson"

# Station history to analyse (London dates, inclusive).
# The collector went live on 19 November 2026, but the first days are not normal: gaps while it moved
# between servers, and a Tube strike on 26 and 27 November. The last week before Christmas is included,
# Christmas week is not.
ANALYSIS_FROM = "2026-11-28"
ANALYSIS_TO = "2026-12-20"

# TfL journey files used as "normal demand": about the same weeks one year earlier.
# TfL publishes journeys with several months of delay.
TRIP_FILES = [
    "432JourneyDataExtract16Nov2025-30Nov2025.csv",
    "433JourneyDataExtract01Dec2025-15Dec2025.csv",
]

# What a trip is worth on average (GBP): TfL's income from cycle hire in 2025/26, 9.6 million,
# divided by 9.0 million hires. https://content.tfl.gov.uk/annual-report-2026.pdf, pages 141 and 14.
# A single ride costs more (1.65), but about 80% of the hires are by members who have already paid.
INCOME_PER_TRIP = 9.6 / 9.0

# What a customer does at an empty station. Every metre to the next bike makes 0.194% of them give up:
# Kabra, Belavin and Girotra, "Bike-Share Systems: Accessibility and Availability",
# Management Science 66(9), 2020, measured in Paris. That is 58% at 300 metres and everyone at 515.
GIVE_UP_PER_METRE = 0.00194

# Only for the lowest estimate: everyone walks if there is a bike this close.
WALK_METRES = 300

# A snapshot counts until the next one, but never longer than this.
# Gaps in the collection are therefore left out instead of guessed.
MAX_SNAPSHOT_MINUTES = 10

# Zones are measured from Charing Cross, the traditional centre of London.
CENTRE_LAT, CENTRE_LON = 51.5081, -0.1248
CENTRAL_KM = 3.5
INNER_KM = 6.0


def find_database(choices=None):
    """The first database that exists: with everything, with only the summary tables, or with demo data."""
    for path in choices or (DATABASE, SUMMARY_DATABASE, DEMO_DATABASE):
        if os.path.exists(path):
            return path
    raise SystemExit("No database yet. The README shows how to build one.")
