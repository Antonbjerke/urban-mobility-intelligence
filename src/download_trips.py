"""Download the TfL journey files listed in config.py (skips files already there)."""
import os

import requests

from config import TRIP_FILES, TRIPS_DIR

BASE_URL = "https://s3-eu-west-1.amazonaws.com/cycling.data.tfl.gov.uk/usage-stats/"


def download(filename):
    path = f"{TRIPS_DIR}/{filename}"
    if os.path.exists(path):
        print(f"already here  {filename}")
        return

    # Write to a temporary name first, so a broken download never looks complete.
    with requests.get(BASE_URL + filename, stream=True, timeout=60) as response:
        response.raise_for_status()
        with open(path + ".part", "wb") as file:
            for chunk in response.iter_content(chunk_size=1_000_000):
                file.write(chunk)
    os.rename(path + ".part", path)
    print(f"downloaded    {filename} ({os.path.getsize(path) / 1e6:.0f} MB)")


if __name__ == "__main__":
    os.makedirs(TRIPS_DIR, exist_ok=True)
    for name in TRIP_FILES:
        download(name)
