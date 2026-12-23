// The forecast from src/forecast.py. It runs in the visitor's browser, so the page needs no server.
// tests/test_page.py checks that both give the same answer.
const Forecast = (() => {
  const STEPS_PER_HOUR = 240;     // 15 seconds: so short that two customers almost never come in the same step
  const HOURS = 3;                // how far ahead customers are counted
  const CAPACITY = 20;            // bikes in a van
  const TURNED_AWAY = 1;          // bring bikes until fewer than one customer is expected to find the station empty
  const STILL_HAS_BIKES = 0.7;    // a station that has bikes runs out 0.7 times as often as calculated
  const GIVE_UP_PER_METRE = 0.00194;

  // One step earlier, for every number of bikes: the average of what can happen in the step.
  // values is changed in place: a new list in every step would make the page ten times slower.
  function stepBack(values, customer, back, atEmpty) {
    const full = values.length - 1, nothing = 1 - customer - back;
    let oneLess = values[0] + atEmpty;                              // with 0 bikes the customer finds none
    for (let bikes = 0; bikes <= full; bikes += 1) {
      const now = values[bikes], oneMore = bikes === full ? now : values[bikes + 1];      // with no free dock it goes elsewhere
      values[bikes] = nothing * now + customer * oneLess + back * oneMore;
      oneLess = now;
    }
  }

  // One station. taken, returned: bikes per hour, one number for every coming hour. For every number of bikes it can
  // have now: the chance that it is empty at the end, and how many customers will have found it empty on the way.
  function lookAhead(taken, returned, docks) {
    const empty = new Float64Array(docks + 1), customers = new Float64Array(docks + 1);
    empty[0] = 1;
    for (let hour = taken.length - 1; hour >= 0; hour -= 1) {
      const customer = taken[hour] / STEPS_PER_HOUR, back = returned[hour] / STEPS_PER_HOUR;
      for (let step = 0; step < STEPS_PER_HOUR; step += 1) {
        stepBack(empty, customer, back, 0);
        stepBack(customers, customer, back, 1);
      }
    }
    return { empty, customers };
  }

  const corrected = (table) => table.map((value, bikes) => (bikes === 0 ? value : value * STILL_HAS_BIKES));

  // The next hours, counted from this minute. At 16:45 the next hour is one quarter of 16 and three quarters of 17.
  // normal: {weekday: 24 numbers, weekend: 24 numbers}. now: {day: 0 for Monday to 6 for Sunday, hour, minute}.
  function comingHours(normal, now, hours) {
    const at = (k) => { const hour = now.hour + k, day = (now.day + Math.floor(hour / 24)) % 7; return normal[day >= 5 ? 'weekend' : 'weekday'][hour % 24]; };
    const part = now.minute / 60;
    return Array.from({ length: hours }, (_, k) => at(k) * (1 - part) + at(k + 1) * part);
  }

  function metres(a, b) {
    const rad = Math.PI / 180, x = (a.lon - b.lon) * rad * Math.cos(51.5 * rad), y = (a.lat - b.lat) * rad;
    return 6371000 * Math.hypot(x, y);
  }

  // stations: {lat, lon, bikes, free, taken, returned, ...}. Returns the same list with the forecast for every station.
  function forAll(stations, now) {
    const withBikes = stations.filter((s) => s.bikes > 0);
    return stations.map((s) => {
      const docks = s.bikes + s.free, next = corrected(lookAhead(comingHours(s.taken, now, 1), comingHours(s.returned, now, 1), docks).empty);
      const findNone = corrected(lookAhead(comingHours(s.taken, now, HOURS), comingHours(s.returned, now, HOURS), docks).customers).slice(s.bikes);     // with 0, 1, 2 ... extra bikes
      const enough = findNone.findIndex((customers) => customers < TURNED_AWAY);
      let nearest = Infinity;
      for (const other of withBikes) if (other !== s) nearest = Math.min(nearest, metres(s, other));
      const customers = findNone[0], bring = Math.min(enough < 0 ? findNone.length - 1 : enough, CAPACITY);
      return { ...s, chance: next[s.bikes], customers, lost: customers * Math.min(1, nearest * GIVE_UP_PER_METRE), bring };
    });
  }

  return { lookAhead, comingHours, forAll };
})();
if (typeof module !== 'undefined') module.exports = Forecast;
