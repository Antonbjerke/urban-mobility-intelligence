"""Work out which borough and zone a station belongs to, from its coordinates.

The TfL API does not say which borough a station is in. We use the official
borough borders (polygons) and test which polygon each station is inside.
"""
import json
import math

from config import BOROUGH_FILE, CENTRE_LAT, CENTRE_LON, CENTRAL_KM, INNER_KM


def point_in_ring(lon, lat, ring):
    """Ray casting: draw a line from the point and count how many borders it crosses.
    An odd number of crossings means the point is inside."""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[j][0], ring[j][1]
        if (y1 > lat) != (y2 > lat):
            crossing = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lon < crossing:
                inside = not inside
        j = i
    return inside


def load_boroughs():
    with open(BOROUGH_FILE) as file:
        features = json.load(file)["features"]

    boroughs = []
    for feature in features:
        geometry = feature["geometry"]
        if geometry["type"] == "Polygon":
            polygons = [geometry["coordinates"]]
        else:
            polygons = geometry["coordinates"]
        for polygon in polygons:
            boroughs.append((feature["properties"]["name"], polygon[0]))
    return boroughs


def find_borough(lat, lon, boroughs):
    for name, ring in boroughs:
        if point_in_ring(lon, lat, ring):
            return name
    return "Unknown"


def distance_km(lat1, lon1, lat2, lon2):
    """Good enough for short distances: treat the ground as flat."""
    dy = (lat2 - lat1) * 111.32
    dx = (lon2 - lon1) * 111.32 * math.cos(math.radians(lat1))
    return math.sqrt(dx * dx + dy * dy)


def find_zone(lat, lon):
    km = distance_km(CENTRE_LAT, CENTRE_LON, lat, lon)
    if km <= CENTRAL_KM:
        return "central"
    elif km <= INNER_KM:
        return "inner"
    return "outer"
