"""All assumptions and paths in one place. Change them here, then rebuild."""

RAW_DIR = "data/raw"
TRIPS_DIR = "data/trips"
DATABASE = "data/bikes.duckdb"
SUMMARY_DATABASE = "data/summary.duckdb"
BOROUGH_FILE = "reference/london_boroughs.geojson"

# Station history to analyse (London dates, inclusive).
# Starts when the collector went live, stops before Christmas week,
# because travel over Christmas says nothing about a normal week.
ANALYSIS_FROM = "2026-11-19"
ANALYSIS_TO = "2026-12-20"

# TfL journey files used as "normal demand": the same weeks one year earlier.
# TfL publishes journeys with several months of delay.
TRIP_FILES = [
    "432JourneyDataExtract16Nov2025-30Nov2025.csv",
    "433JourneyDataExtract01Dec2025-15Dec2025.csv",
]

# Price per started 30 minutes, single ride (GBP). Checked on TfL's website 22 December 2026:
# https://tfl.gov.uk/how-to-pay/check-travel-costs/santander-cycles-what-you-pay
PRICE_CLASSIC = 1.65
PRICE_EBIKE = 3.00

# A customer who finds an empty station may walk to another one this close.
WALK_METRES = 300

# A snapshot counts until the next one, but never longer than this.
# Gaps in the collection are therefore left out instead of guessed.
MAX_SNAPSHOT_MINUTES = 10

# Zones are measured from Charing Cross, the traditional centre of London.
CENTRE_LAT, CENTRE_LON = 51.5081, -0.1248
CENTRAL_KM = 3.5
INNER_KM = 6.0
