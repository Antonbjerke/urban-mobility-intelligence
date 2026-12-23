"""Dashboard for people who are not technical.

    streamlit run dashboard/app.py
    streamlit run dashboard/app.py -- data/demo.duckdb      # another database

Every page answers one question in one sentence first. Tables and method are folded away
for those who want them.
"""
import os
import sys

import altair as alt
import duckdb
import streamlit as st

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "src"))
import config
from ask import MAX_ROWS, all_names, ask, explain, open_locked

BLUE, ORANGE = "#2a78d6", "#eb6834"

# These work without an AI key: the SQL is already written.
EXAMPLES = {
    "Which five stations lose the most trips?":
        """SELECT name AS "Station", borough AS "Area", round(lost_trips_week) AS "Lost trips a week"
           FROM station_summary ORDER BY lost_trips_week DESC LIMIT 5""",
    "Which area loses the largest share of its trips?":
        """SELECT borough AS "Area", round(100 * loss_rate, 1) AS "Lost share (%)"
           FROM borough_summary ORDER BY loss_rate DESC LIMIT 5""",
    "Which stations are full most of the day?":
        """SELECT name AS "Station", borough AS "Area", round(full_hours_day, 1) AS "Hours full per day"
           FROM station_summary ORDER BY full_hours_day DESC LIMIT 5""",
}

st.set_page_config(page_title="London bike hire", layout="centered")


# ---------------------------------------------------------------- Helpers
try:
    DATABASE = config.find_database([word for word in sys.argv[1:] if word.endswith(".duckdb")])
except SystemExit as message:
    st.error(str(message))
    st.stop()


@st.cache_data
def query(sql, parameters, built):
    """'built' is the time of the last build, so new data empties the cache."""
    db = open_locked(DATABASE)
    try:
        return db.execute(sql, parameters or []).df()
    finally:
        db.close()


def get(sql, parameters=None):
    return query(sql, parameters, os.path.getmtime(DATABASE))


@st.cache_data(ttl=3600, max_entries=200, show_spinner="Looking it up")
def answer(question, built):
    """One question is one call to the AI. Without the cache, every click on the page would ask and pay again."""
    sql, table = ask(question, DATABASE)
    return sql, table, None if sql is None else explain(question, table, all_names(DATABASE))


def about(number):
    """Round so that an estimate looks like an estimate: 4,137 -> 4,100."""
    step = 1000 if number >= 10000 else 100 if number >= 1000 else 10 if number >= 100 else 1
    return f"{round(number / step) * step:,.0f}"


# ---------------------------------------------------------------- Top of the page
try:
    info = get("SELECT * FROM build_info").iloc[0]
except duckdb.Error:
    st.error("The data is being updated, or the last update did not finish. Try again in a few minutes.")
    st.stop()
total = get("""
    SELECT SUM(lost_trips_week) AS lost, SUM(lost_trips_week_low) AS low, SUM(lost_trips_week_high) AS high,
           SUM(lost_gbp_week) AS pounds, SUM(trips_week) / SUM(lost_trips_week) AS one_in,
           COUNT(*) / (SUM(empty_hours_day) / 24) AS empty_one_in
    FROM station_summary""").iloc[0]

st.title(f"Empty bike stations cost about {about(total.lost)} trips a week")
if info.is_demo:
    st.warning("Demo: stations and journeys are real, but bike availability is simulated.")
st.write(f"That is 1 in {total.one_in:.0f} trips, worth about £{about(total.pounds)}. Nobody can see what a customer does at an "
         f"empty station. If everyone walks up to 300 metres it is {about(total.low)} trips, if everyone gives up {about(total.high)}.")

overview, area_page, station_page, ask_page = st.tabs(["Overview", "My area", "My station", "Ask a question"])

# ---------------------------------------------------------------- Overview
with overview:
    a, b, c = st.columns(3)
    a.metric("Empty at any moment", f"1 in {total.empty_one_in:.0f} stations")
    b.metric("Trips lost per week", f"about {about(total.lost)}")
    c.metric("Value per week", f"about £{about(total.pounds)}")

    st.subheader("If a van has time to spare, refill these first")
    day_type = "weekday" if st.radio("Day", ["Weekdays", "Weekends"], horizontal=True,
                                     label_visibility="collapsed") == "Weekdays" else "weekend"
    st.dataframe(
        get("""SELECT name AS station, printf('%02d:00', from_hour) AS before, bikes_to_bring, lost_trips
               FROM refill_list WHERE day_type = ? AND priority <= 5 ORDER BY priority""", [day_type]),
        hide_index=True, width="stretch",
        column_config={
            "station": "Station", "before": "Needs bikes by",
            "bikes_to_bring": st.column_config.NumberColumn("Bring", format="%d bikes"),
            "lost_trips": st.column_config.NumberColumn("Trips lost per day", format="%.1f")})
    st.caption("The worst three hours of each station. The number of bikes is enough on four days out of five, but never more than the 20 a van can carry.")

    st.subheader("When the trips are lost")
    zones = get("""
        SELECT CASE s.zone WHEN 'central' THEN 'City centre' ELSE 'Rest of London' END AS place,
               l.hour, SUM(l.lost_trips) AS lost_trips
        FROM lost_hour l JOIN station_summary s USING (station_id)
        WHERE l.day_type = 'weekday' GROUP BY ALL ORDER BY l.hour""")
    colour = alt.Color("place:N", title=None, legend=alt.Legend(orient="top"),
                       scale=alt.Scale(domain=["City centre", "Rest of London"], range=[BLUE, ORANGE]))
    x = alt.X("hour:Q", title=None, scale=alt.Scale(domain=[0, 23]),
              axis=alt.Axis(values=[0, 6, 12, 18, 23], grid=False,
                            labelExpr="(datum.value < 10 ? '0' : '') + datum.value + ':00'"))
    st.altair_chart(alt.Chart(zones).mark_line(strokeWidth=3).encode(
        x=x, y=alt.Y("lost_trips:Q", title=None, axis=alt.Axis(tickCount=4)), color=colour,
        tooltip=[alt.Tooltip("place:N", title="Where"), alt.Tooltip("hour:Q", title="Hour"),
                 alt.Tooltip("lost_trips:Q", title="Trips lost", format=".0f")]), width="stretch")
    st.caption("Trips lost per hour on an average weekday.")

    with st.expander("See it on a map"):
        st.write("Every circle is a station. The bigger the circle, the more trips are lost there.")
        st.map(get("SELECT lat, lon, sqrt(lost_trips_week) * 35 AS size FROM station_summary WHERE lost_trips_week > 1"),
               size="size", color="#2a78d688", zoom=11)

    with st.expander("How sure are we?"):
        st.write(f"""
- **What we know:** how many bikes every station had, every 5 minutes from {info.from_date:%d %B} to {info.to_date:%d %B %Y}.
- **What we estimate:** how many customers were turned away. We use the number of trips from the same station and hour one year earlier.
- **What we assume:** the further away the next bike is, the more customers give up: 0.194% per metre, measured in a study of bike hire in Paris. Our own data points to a somewhat higher loss: there, roughly 4 in 10 customers go on to another station, and the estimate assumes a little more than half.
- **What a trip is worth:** £{config.INCOME_PER_TRIP:.2f}, TfL's income from cycle hire divided by the number of hires. Most hires are by members who have already paid.
- **What makes the figure too low:** trips that were already lost last year are not in the numbers.""")

# ---------------------------------------------------------------- My area
with area_page:
    areas = get("SELECT *, RANK() OVER (ORDER BY lost_trips_week DESC) AS place FROM borough_summary ORDER BY borough")
    worst_area = int(areas["lost_trips_week"].argmax())
    area = areas[areas["borough"] == st.selectbox("Choose your area", areas["borough"], index=worst_area)].iloc[0]

    st.subheader(f"{area.borough} loses about {about(area.lost_trips_week)} trips a week")
    st.write(f"That is {area.loss_rate:.1%} of its trips, and number {area.place} of {len(areas)} areas.")

    st.markdown("**The stations that lose the most**")
    st.dataframe(
        get("""SELECT name, lost_trips_week, empty_hours_day,
                      printf('%02d:00', worst_hour) || CASE worst_day_type WHEN 'weekend' THEN ', weekends' ELSE '' END AS worst
               FROM station_summary WHERE borough = ? ORDER BY loss_rank_borough LIMIT 5""", [area.borough]),
        hide_index=True, width="stretch",
        column_config={
            "name": "Station", "worst": "Worst time",
            "lost_trips_week": st.column_config.NumberColumn("Trips lost per week", format="%.0f"),
            "empty_hours_day": st.column_config.NumberColumn("Empty per day", format="%.1f hours")})

    with st.expander("Compare all areas"):
        st.altair_chart(
            alt.Chart(areas).mark_bar(color=BLUE, cornerRadiusEnd=4).encode(
                x=alt.X("lost_trips_week:Q", title="Trips lost per week", axis=alt.Axis(tickCount=5)),
                y=alt.Y("borough:N", sort="-x", title=None, axis=alt.Axis(labelLimit=220)),
                tooltip=[alt.Tooltip("borough:N", title="Area"),
                         alt.Tooltip("lost_trips_week:Q", title="Trips lost per week", format=",.0f"),
                         alt.Tooltip("loss_rate:Q", title="Share of all trips", format=".1%")]),
            width="stretch")
    with st.expander("All stations in the area"):
        st.dataframe(
            get("""SELECT name, NULLIF(trips_week, 0) AS trips_week, IF(trips_week > 0, lost_trips_week, NULL) AS lost_trips_week,
                          IF(trips_week > 0, lost_trips_week_low, NULL) AS lost_trips_week_low,
                          IF(trips_week > 0, lost_trips_week_high, NULL) AS lost_trips_week_high, empty_hours_day, full_hours_day
                   FROM station_summary WHERE borough = ? ORDER BY loss_rank_borough""", [area.borough]),
            hide_index=True, width="stretch",
            column_config={
                "name": "Station",
                "trips_week": st.column_config.NumberColumn("Trips/week", format="%.0f"),
                "lost_trips_week": st.column_config.NumberColumn("Lost", format="%.0f"),
                "lost_trips_week_low": st.column_config.NumberColumn("Lost if all walk 300 m", format="%.0f"),
                "lost_trips_week_high": st.column_config.NumberColumn("Lost if all give up", format="%.0f"),
                "empty_hours_day": st.column_config.NumberColumn("Hours empty/day", format="%.1f"),
                "full_hours_day": st.column_config.NumberColumn("Hours full/day", format="%.1f")})
        st.caption("None: there are no journeys from last year, so the loss is unknown.")

# ---------------------------------------------------------------- My station
with station_page:
    names = get("SELECT name FROM station_summary ORDER BY name")["name"]
    worst = get("SELECT name FROM station_summary ORDER BY loss_rank LIMIT 1").iloc[0, 0]
    name = st.selectbox("Choose your station", names, index=int((names == worst).argmax()))
    row = get("SELECT * FROM station_summary WHERE name = ?", [name]).iloc[0]

    if row.trips_week == 0:
        st.subheader("The loss at this station is unknown")
        st.write(f"It is empty about {row.empty_hours_day:.1f} hours a day, but there are no journeys from last year to compare with.")
    elif row.lost_trips_week < 0.5:
        st.subheader("This station almost never loses a trip")
        st.write(f"It is empty about {row.empty_hours_day:.1f} hours a day, but not when customers need it.")
    else:
        st.subheader(f"This station loses about {about(row.lost_trips_week)} trips a week")
        st.write(f"It is empty about {row.empty_hours_day:.1f} hours a day. "
                 f"The worst time is around {int(row.worst_hour):02d}:00 on {row.worst_day_type}s.")

    hours = get("""SELECT printf('%02d', hour) AS hour, lost_trips, trips_out, empty_share
                   FROM lost_hour WHERE station_id = ? AND day_type = 'weekday' ORDER BY 1""", [int(row.station_id)])

    def hour_bars(column, title, colour, number):
        return alt.Chart(hours).mark_bar(color=colour, cornerRadiusEnd=3).encode(
            x=alt.X("hour:O", title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True)),
            y=alt.Y(f"{column}:Q", title=None, axis=alt.Axis(format=number, tickCount=4)),
            tooltip=[alt.Tooltip("hour:O", title="Hour"), alt.Tooltip(f"{column}:Q", title=title, format=number)])

    st.markdown("**Trips lost, hour by hour on an average weekday**")
    st.altair_chart(hour_bars("lost_trips", "Trips lost", BLUE, ".1f"), width="stretch")
    with st.expander("Why those hours?"):
        st.write("A trip is lost when customers want a bike, the station is empty and the next bike is too far away.")
        st.markdown("**Customers who normally start here**")
        st.altair_chart(hour_bars("trips_out", "Trips", BLUE, ".0f"), width="stretch")
        st.markdown("**How much of the hour the station is empty**")
        st.altair_chart(hour_bars("empty_share", "Empty", ORANGE, ".0%"), width="stretch")

# ---------------------------------------------------------------- Ask a question
with ask_page:
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    question = st.text_input("Ask anything about the stations", disabled=not has_key, max_chars=200,
                             placeholder="Which station in Camden should we fix first?")
    if not has_key:
        st.info("Free questions need an AI key, which is not set up here. The examples below work without it.")
    example = st.pills("Or try one of these", list(EXAMPLES))

    sql = table = sentence = None
    try:
        if question:
            sql, table, sentence = answer(question, os.path.getmtime(DATABASE))
            if sql is None:
                st.warning("The data cannot answer that question.")
        elif example:
            sql, table = EXAMPLES[example], get(EXAMPLES[example])
    except (ValueError, duckdb.Error) as error:         # the query was refused or did not work
        print(error)
        st.error("That did not work. Try asking in another way.")
    except Exception as error:                          # no answer from the AI: wrong key, no money left, no internet
        print(error)
        st.error("The AI did not answer. The reason is shown in the terminal where the dashboard was started.")

    if table is not None:
        if sentence:
            st.subheader(sentence)
        st.dataframe(table, hide_index=True, width="stretch")
        if len(table) == MAX_ROWS:
            st.caption(f"Only the first {MAX_ROWS} rows are shown.")
        with st.expander("Show how the answer was found"):
            st.code(sql, language="sql")

st.caption("A student project, not affiliated with TfL or Santander. Powered by TfL Open Data. "
           "Contains OS data © Crown copyright and database rights 2016 and Geomni UK Map data © and database rights 2019.")
