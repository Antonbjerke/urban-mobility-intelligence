"""Is the forecast better than a simple guess?

    python src/check_forecast.py

Every whole hour of the collected weeks the forecast gets the number of bikes at that moment and nothing else from
these weeks. One hour later the answer is known.

1. How much has the calculation to be corrected? A station that still has bikes runs out less often than calculated.
   The number is measured with one week hidden at a time. It should be about the same every time.
2. Can the chance be trusted? When it says 70%, the station should be empty 7 times out of 10.
3. Does it see new empty stations coming? The simplest guess, that nothing changes, never does.
4. Does it help a van? Lists of 20 stations are compared. The van needs half an hour to get there, so what
   counts is how many of the trips that are lost in the three hours after that are lost at stations on the list.

With scikit-learn installed (pip install scikit-learn) it is also compared with a machine-learning model.
The results are saved in the table forecast_test.
"""
import sys

import duckdb
import numpy as np

import config
from forecast import HOURS, STILL_HAS_BIKES, corrected, look_ahead
from history import PER_HOUR, History, coming_sum

LIST = 20                       # stations on a list
FIRST_HOUR, LAST_HOUR = 5, 21   # when vans drive
WARNING = 0.2                   # warn when the chance is at least this high


def ask_forecast(world, rows):
    """The forecast at every whole hour: chance of being empty in an hour, and trips lost in the next three hours."""
    stations = np.arange(len(world.stations))
    tables = {}
    chance, lost = np.zeros((2, len(rows), len(stations)))
    for i, t in enumerate(rows):
        clock = (world.weekend[t], world.hour[t])
        if clock not in tables:
            hours = [np.array([normal[clock[0], (clock[1] + k) % 24] for k in range(HOURS)])
                     for normal in (world.taken, world.returned)]
            tables[clock] = (corrected(look_ahead(*(h[:1] for h in hours), world.docks)[0]),
                             corrected(look_ahead(*hours, world.docks)[1]))
        empty, customers = tables[clock]
        chance[i] = empty[stations, world.bikes[t]]
        lost[i] = customers[stations, world.bikes[t]] * world.give_up[t]
    return chance, lost


def right_correction(chance, empty_later, use):
    """The number that makes the squared error of the chance as small as possible."""
    calculated = chance[use] / STILL_HAS_BIKES
    return (calculated * empty_later[use]).sum() / (calculated ** 2).sum()


def usual(world, rows, values):
    """The average of the same station, hour and day type in the other weeks."""
    week = np.array([day.isocalendar().week for day in world.day[rows]])
    result = np.zeros((len(rows), len(world.stations)))
    for i, t in enumerate(rows):
        same = (world.hour[rows] == world.hour[t]) & (world.weekend[rows] == world.weekend[t]) & (week != week[i])
        if same.any():
            result[i] = values[same].mean(axis=0)
    return result


def caught(lists, lost):
    """Share of the lost trips that are lost at the 20 stations with the highest number in each row."""
    best = np.argsort(-lists, axis=1, kind="stable")[:, :LIST]
    return np.take_along_axis(lost, best, axis=1).sum() / lost.sum() if lost.sum() > 0 else 0.0


def machine_learning(world, rows, known, empty_later, chance):
    """Gradient boosting: hundreds of small decision trees, where each one corrects the mistakes of the ones before.
    Trained on all weeks but the last, tested on the last week."""
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier
    except ImportError:
        return None
    before = np.maximum(rows - PER_HOUR, 0)
    next_hour = [np.array([normal[world.weekend[t], world.hour[t]] for t in rows]) for normal in (world.taken, world.returned)]
    clock = [np.repeat(column[rows][:, None], len(world.stations), axis=1) for column in (world.hour, world.weekend)]
    facts = np.stack([world.bikes[rows], world.free[rows], world.bikes[rows] - world.bikes[before], *next_hour, *clock, chance], axis=-1)
    last_week = world.day[rows] > world.day.max() - np.timedelta64(7, "D")
    model = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.06, min_samples_leaf=300, random_state=1)
    train, test = known & ~last_week[:, None], known & last_week[:, None]
    model.fit(facts[train], empty_later[train])
    guesses = world.is_empty[rows][test], chance[test], model.predict_proba(facts[test])[:, 1]
    return [np.mean((guess - empty_later[test].astype(float)) ** 2) for guess in guesses]


def check(database):
    db = duckdb.connect(database)
    world = History(db)
    db.execute("CREATE OR REPLACE TABLE forecast_test (test VARCHAR, name VARCHAR, value DOUBLE)")
    rows = np.flatnonzero(world.minute < 5)
    rows = rows[rows + PER_HOUR < len(world.day)]
    if len(rows) == 0:
        print("Not enough data: the test needs more than one hour.")
        db.close()
        return
    later = rows + PER_HOUR
    known = world.is_open[rows] & world.is_open[later]
    empty_now, empty_later = world.is_empty[rows], world.is_empty[later]
    chance, lost = ask_forecast(world, rows)

    def save(test, name, value):
        db.execute("INSERT INTO forecast_test VALUES (?, ?, ?)", [test, name, float(value)])

    has_bikes = known & ~empty_now
    week = np.array([day.isocalendar().week for day in world.day[rows]])
    print(f"1. Stations that still have bikes run out {right_correction(chance, empty_later, has_bikes):.2f} times as often as "
          f"calculated. The forecast uses {STILL_HAS_BIKES}.\n   With one week hidden at a time:",
          ", ".join(f"{right_correction(chance, empty_later, has_bikes & (week != w)[:, None]):.2f}" for w in np.unique(week)
                    if (has_bikes & (week != w)[:, None] & (chance > 0)).any()))

    print("\n2. Can the chance be trusted? Stations that still have bikes"
          "\n   the forecast says    they ran out    number of forecasts")
    for low in np.arange(0, 1, 0.1):
        group = has_bikes & (chance >= low) & (chance < low + 0.1)
        if not group.any():
            continue
        says, happened = chance[group].mean(), empty_later[group].mean()
        save("trust", f"{says:.2f}", happened)
        print(f"{says:17.0%}{happened:15.0%}{group.sum():20,}")
    already = known & empty_now
    print(f"   Stations that are empty now: it says {chance[already].mean():.0%}, and {empty_later[already].mean():.0%} were empty an hour later.")

    warned, came = has_bikes & (chance >= WARNING), has_bikes & empty_later
    found, right = empty_later[warned].sum() / came.sum(), empty_later[warned].mean()
    save("warning", "found", found)
    save("warning", "right", right)
    print(f"\n3. New empty stations: with a warning at {WARNING:.0%} it finds {found:.0%} of them, and {right:.0%} of the warnings are right."
          "\n   'Nothing changes' finds 0%.")

    lost_after = coming_sum(world.lost, wait=PER_HOUR // 2)[rows]
    coming, returning = (coming_sum(flow, rows=HOURS * PER_HOUR + PER_HOUR // 2)[rows] for flow in (world.customers, world.returns))
    lists = {"empty now, most customers first": empty_now * world.coming_customers[rows] * world.give_up[rows],
             "the usual worst at this hour": usual(world, rows, lost_after),
             "customers - returned - bikes now": np.maximum(coming - returning - world.bikes[rows], 0) * world.give_up[rows],
             "the forecast": lost, "perfect, seen afterwards": lost_after}
    print(f"\n4. Share of the lost trips that a list of {LIST} stations catches\n{'':36}weekday   weekend")
    for name, numbers in lists.items():
        numbers = np.where(world.is_open[rows], numbers, -1)            # nobody drives to a closed station
        shares = []
        for weekend in (0, 1):
            driving = (world.weekend[rows] == weekend) & (world.hour[rows] >= FIRST_HOUR) & (world.hour[rows] <= LAST_HOUR)
            shares.append(caught(numbers[driving], lost_after[driving]))
            save("list " + ("weekend" if weekend else "weekday"), name, shares[-1])
        print(f"   {name:32}{shares[0]:8.0%}{shares[1]:10.0%}")

    errors = machine_learning(world, rows, known, empty_later, chance)
    if errors:
        for name, value in zip(("nothing changes", "the forecast", "machine learning"), errors):
            save("error", name, value)
        print("\n5. Average squared error of the chance in the last week, 0 is perfect: nothing changes {:.4f}, "
              "the forecast {:.4f}, machine learning {:.4f}".format(*errors))
    db.close()


if __name__ == "__main__":
    check(config.find_database(sys.argv[1:2] or [config.DATABASE]))
