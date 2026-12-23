"""The page in docs/ has its own copy of the forecast, in JavaScript. It must give the same answers as the one in Python."""
import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from forecast import coming_hours, corrected, go_first, look_ahead

RUN = """const Forecast = require("./docs/forecast.js");
const { stations, now } = JSON.parse(require("fs").readFileSync(0));
console.log(JSON.stringify(Forecast.forAll(stations, now)));"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize("now", [datetime(2026, 12, 2, 8, 20), datetime(2026, 12, 4, 22, 45), datetime(2026, 12, 6, 23, 5)])
def test_the_page_and_python_give_the_same_forecast(now):
    random = np.random.default_rng(1)
    n = 40
    stations = [{"station_id": i, "lat": 51.5 + random.uniform(-0.02, 0.02), "lon": random.uniform(-0.2, 0)} for i in range(n)]
    taken, returned = random.uniform(0, 25, (2, 24, n)), random.uniform(0, 12, (2, 24, n))
    bikes, free = random.integers(0, 8, n), random.integers(1, 30, n)

    sent = [{**s, "bikes": int(bikes[i]), "free": int(free[i]),
             "taken": {"weekday": list(taken[0, :, i]), "weekend": list(taken[1, :, i])},
             "returned": {"weekday": list(returned[0, :, i]), "weekend": list(returned[1, :, i])}} for i, s in enumerate(stations)]
    clock = {"day": now.weekday(), "hour": now.hour, "minute": now.minute}
    answer = subprocess.run(["node", "-e", RUN], input=json.dumps({"stations": sent, "now": clock}),
                            capture_output=True, text=True, check=True)
    page = {s["station_id"]: s for s in json.loads(answer.stdout)}

    chance = corrected(look_ahead(coming_hours(taken, now, 1), coming_hours(returned, now, 1), bikes + free)[0])
    assert [page[i]["chance"] for i in range(n)] == pytest.approx([chance[i, bikes[i]] for i in range(n)])
    ranked = go_first(stations, bikes, free, taken, returned, now)
    assert len(ranked) == sum(s["bring"] > 0 for s in page.values()) > 10
    assert max(station["bring"] for station in ranked) == 20            # never more than a van can carry
    for station in ranked:
        same = page[station["station_id"]]
        assert (station["bring"], station["bikes"]) == (same["bring"], same["bikes"])
        assert station["customers"] == pytest.approx(same["customers"])
        assert station["lost"] == pytest.approx(same["lost"], rel=1e-3)


def test_every_file_the_page_asks_for_exists():
    code = Path("docs/page.js").read_text()
    asked_for = set(re.findall(r"rows\('(\w+)'\)", code)) - set(re.findall(r"dash\.calc\('(\w+)'", code))
    assert len(asked_for) > 10
    assert asked_for <= {file.stem for file in Path("docs/data").glob("*.json")}
