"""Dashboard for people who are not technical.

    streamlit run dashboard/app.py

Every page answers one question in one sentence first. Tables and method are folded away
for those who want them. Uses the first database that exists: data/bikes.duckdb (everything),
data/summary.duckdb (only the summary tables) or data/demo.duckdb (simulated).
"""
import os
import sys

import altair as alt
import streamlit as st

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "src"))
import config
from ask import ask, explain, open_locked

BLUE, ORANGE = "#2a78d6", "#eb6834"
CHOICES = [config.DATABASE, config.SUMMARY_DATABASE, "data/demo.duckdb"]
DATABASE = next((path for path in CHOICES if os.path.exists(path)), CHOICES[-1])

# These work without an AI key: the SQL is already written.
EXAMPLES = {
    "Which five stations lose the most money?":
        """SELECT name AS "Station", borough AS "Area", round(lost_gbp_week) AS "Lost per week (£)"
           FROM station_summary ORDER BY lost_gbp_week DESC LIMIT 5""",
    "Which area loses the largest share of its fares?":
        """SELECT borough AS "Area", round(100 * loss_rate, 1) AS "Lost share (%)"
           FROM borough_summary ORDER BY loss_rate DESC LIMIT 5""",
    "Which stations are full most of the day?":
        """SELECT name AS "Station", borough AS "Area", round(full_hours_day, 1) AS "Hours full per day"
           FROM station_summary ORDER BY full_hours_day DESC LIMIT 5""",
}

st.set_page_config(page_title="London bike hire", layout="centered")


# ---------------------------------------------------------------- Helpers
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


def about(amount):
    """Round money so that an estimate looks like an estimate: 18,986 -> £19,000."""
    step = 1000 if amount >= 10000 else 100 if amount >= 1000 else 10 if amount >= 100 else 1
    return f"£{round(amount / step) * step:,.0f}"


def pence(share):
    return f"{share * 100:.0f}p of every £1"


def part_of_day(hour):
    if hour >= 22 or hour <= 4:
        return "at night"
    if hour <= 8:
        return "in the early morning"
    if hour <= 11:
        return "in the late morning"
    if hour <= 16:
        return "in the afternoon"
    return "in the evening"


# ---------------------------------------------------------------- Top of the page
if not os.path.exists(DATABASE):
    st.error("No database yet. Run: python src/build_database.py")
    st.stop()

info = get("SELECT * FROM build_info").iloc[0]
total = get("""
    SELECT SUM(lost_gbp_week) AS high, SUM(lost_gbp_week_min) AS low, SUM(lost_trips_week) AS trips,
           SUM(lost_gbp_week) / SUM(revenue_week) AS share, COUNT(*) / (SUM(empty_hours_day) / 24) AS one_in
    FROM station_summary""").iloc[0]

st.title(f"Empty bike stations cost up to {about(total.high)} a week")
if info.is_demo:
    st.warning("Demo: stations and journeys are real, but bike availability is simulated.")
st.write(f"That is if every customer who finds an empty station gives up. "
         f"If they walk to another station nearby instead, it is about {about(total.low)}.")

overview, area_page, station_page, ask_page = st.tabs(["Overview", "My area", "My station", "Ask a question"])

# ---------------------------------------------------------------- Overview
with overview:
    a, b, c = st.columns(3)
    a.metric("Empty at any moment", f"1 in {total.one_in:.0f} stations")
    b.metric("Trips lost per week", f"up to {round(total.trips, -3):,.0f}")
    c.metric("Fares lost", f"up to {total.share * 100:.0f}p per £1")

    st.subheader("Refill these stations first")
    day_type = "weekday" if st.radio("Day", ["Weekdays", "Weekends"], horizontal=True,
                                     label_visibility="collapsed") == "Weekdays" else "weekend"
    st.dataframe(
        get("""SELECT name AS station, printf('%02d:00', from_hour) AS before, bikes_to_bring,
                      COALESCE(take_from, 'Depot') AS take_from, lost_gbp
               FROM van_list WHERE day_type = ? AND priority <= 5 ORDER BY priority""", [day_type]),
        hide_index=True, width="stretch",
        column_config={
            "station": "Go to", "before": "Before", "take_from": "Take bikes from",
            "bikes_to_bring": st.column_config.NumberColumn("Bring", format="%d bikes"),
            "lost_gbp": st.column_config.NumberColumn("Loss per day", format="£%.0f")})

    zones = get("""
        SELECT CASE s.zone WHEN 'central' THEN 'City centre' ELSE 'Rest of London' END AS place,
               l.hour, AVG(l.empty_share) AS empty_share
        FROM lost_hour l JOIN station_summary s USING (station_id)
        WHERE l.day_type = 'weekday' GROUP BY ALL ORDER BY l.hour""")
    peak = {place: int(rows.loc[rows["empty_share"].idxmax(), "hour"]) for place, rows in zones.groupby("place")}
    st.subheader(f"The centre runs out {part_of_day(peak['City centre'])}, "
                 f"the rest of London {part_of_day(peak['Rest of London'])}")
    colour = alt.Color("place:N", legend=None,
                       scale=alt.Scale(domain=["City centre", "Rest of London"], range=[BLUE, ORANGE]))
    x = alt.X("hour:Q", title=None, scale=alt.Scale(domain=[0, 23]),
              axis=alt.Axis(values=[0, 6, 12, 18, 23], grid=False,
                            labelExpr="(datum.value < 10 ? '0' : '') + datum.value + ':00'"))
    lines = alt.Chart(zones).mark_line(strokeWidth=3).encode(
        x=x, y=alt.Y("empty_share:Q", title=None, axis=alt.Axis(format="%", tickCount=4)), color=colour,
        tooltip=[alt.Tooltip("place:N", title="Where"), alt.Tooltip("hour:Q", title="Hour"),
                 alt.Tooltip("empty_share:Q", title="Stations empty", format=".0%")])
    labels = alt.Chart(zones[[hour == peak[place] for hour, place in zip(zones["hour"], zones["place"])]]).mark_text(
        dy=-12, fontSize=14, fontWeight="bold", align="center", dx=30).encode(
        x=x, y="empty_share:Q", text="place:N", color=colour)
    st.altair_chart(lines + labels, width="stretch")
    st.caption("Share of stations without a bike, hour by hour on weekdays.")

    with st.expander("See it on a map"):
        st.write("Every dot is a station. A bigger dot loses more money.")
        st.map(get("SELECT lat, lon, lost_gbp_week * 2 + 15 AS size FROM station_summary WHERE lost_gbp_week > 1"),
               size="size", color="#d03b3b88", zoom=11)

    with st.expander("How sure are we?"):
        st.write(f"""
- **What we know:** how many bikes every station had, every 5 minutes from {info.from_date:%d %B} to {info.to_date:%d %B %Y}.
- **What we estimate:** how many customers were turned away. We use the number of trips from the same station and hour one year earlier.
- **What makes the figure too high:** we use single-ride prices ({config.PRICE_CLASSIC:.2f} and {config.PRICE_EBIKE:.2f} pounds). Customers with a pass pay less per trip.
- **What makes it too low:** trips that were already lost last year are not in the numbers.""")

# ---------------------------------------------------------------- My area
with area_page:
    areas = get("SELECT *, RANK() OVER (ORDER BY lost_gbp_week DESC) AS place FROM borough_summary ORDER BY borough")
    worst_area = int(areas["lost_gbp_week"].argmax())
    area = areas[areas["borough"] == st.selectbox("Choose your area", areas["borough"], index=worst_area)].iloc[0]

    st.subheader(f"{area.borough} loses up to {about(area.lost_gbp_week)} a week")
    st.write(f"That is {pence(area.loss_rate)} in fares, and number {area.place} of {len(areas)} areas.")

    st.markdown("**The stations that lose the most**")
    st.dataframe(
        get("""SELECT name, lost_gbp_week, empty_hours_day,
                      printf('%02d:00', worst_hour) || CASE worst_day_type WHEN 'weekend' THEN ', weekends' ELSE '' END AS worst
               FROM station_summary WHERE borough = ? ORDER BY loss_rank_borough LIMIT 5""", [area.borough]),
        hide_index=True, width="stretch",
        column_config={
            "name": "Station", "worst": "Worst time",
            "lost_gbp_week": st.column_config.NumberColumn("Lost per week", format="£%.0f"),
            "empty_hours_day": st.column_config.NumberColumn("Empty per day", format="%.1f hours")})

    with st.expander("Compare all areas"):
        st.altair_chart(
            alt.Chart(areas).mark_bar(color=BLUE, cornerRadiusEnd=4).encode(
                x=alt.X("lost_gbp_week:Q", title="Lost per week, up to (£)", axis=alt.Axis(tickCount=5)),
                y=alt.Y("borough:N", sort="-x", title=None, axis=alt.Axis(labelLimit=220)),
                tooltip=[alt.Tooltip("borough:N", title="Area"),
                         alt.Tooltip("lost_gbp_week:Q", title="Lost per week (£)", format=",.0f"),
                         alt.Tooltip("loss_rate:Q", title="Share of fares", format=".1%")]),
            width="stretch")
    with st.expander("All stations in the area"):
        st.dataframe(
            get("""SELECT name, trips_week, revenue_week, lost_gbp_week, lost_gbp_week_min, empty_hours_day, full_hours_day
                   FROM station_summary WHERE borough = ? ORDER BY loss_rank_borough""", [area.borough]),
            hide_index=True, width="stretch",
            column_config={
                "name": "Station",
                "trips_week": st.column_config.NumberColumn("Trips/week", format="%.0f"),
                "revenue_week": st.column_config.NumberColumn("Fares/week", format="£%.0f"),
                "lost_gbp_week": st.column_config.NumberColumn("Lost, at most", format="£%.0f"),
                "lost_gbp_week_min": st.column_config.NumberColumn("Lost, at least", format="£%.0f"),
                "empty_hours_day": st.column_config.NumberColumn("Hours empty/day", format="%.1f"),
                "full_hours_day": st.column_config.NumberColumn("Hours full/day", format="%.1f")})

# ---------------------------------------------------------------- My station
with station_page:
    names = get("SELECT name FROM station_summary ORDER BY name")["name"]
    worst = get("SELECT name FROM station_summary ORDER BY loss_rank LIMIT 1").iloc[0, 0]
    name = st.selectbox("Choose your station", names, index=int((names == worst).argmax()))
    row = get("SELECT * FROM station_summary WHERE name = ?", [name]).iloc[0]

    if row.lost_trips_week < 0.5:
        st.subheader("This station almost never loses a trip")
        st.write(f"It is empty about {row.empty_hours_day:.1f} hours a day, but not when customers need it.")
    else:
        st.subheader(f"This station loses up to {about(row.lost_gbp_week)} a week")
        st.write(f"It is empty about {row.empty_hours_day:.1f} hours a day. "
                 f"The worst time is around {int(row.worst_hour):02d}:00 on {row.worst_day_type}s.")

    hours = get("""SELECT printf('%02d', hour) AS hour, lost_trips_max, trips_out, empty_share
                   FROM lost_hour WHERE station_id = ? AND day_type = 'weekday' ORDER BY 1""", [int(row.station_id)])

    def hour_bars(column, title, colour, number):
        return alt.Chart(hours).mark_bar(color=colour, cornerRadiusEnd=3).encode(
            x=alt.X("hour:O", title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True)),
            y=alt.Y(f"{column}:Q", title=None, axis=alt.Axis(format=number, tickCount=4)),
            tooltip=[alt.Tooltip("hour:O", title="Hour"), alt.Tooltip(f"{column}:Q", title=title, format=number)])

    st.markdown("**Trips lost, hour by hour on an average weekday**")
    st.altair_chart(hour_bars("lost_trips_max", "Trips lost", BLUE, ".1f"), width="stretch")
    with st.expander("Why those hours?"):
        st.write("A trip is lost when customers want a bike and the station is empty at the same time.")
        st.markdown("**Customers who normally start here**")
        st.altair_chart(hour_bars("trips_out", "Trips", BLUE, ".0f"), width="stretch")
        st.markdown("**How much of the hour the station is empty**")
        st.altair_chart(hour_bars("empty_share", "Empty", ORANGE, ".0%"), width="stretch")

# ---------------------------------------------------------------- Ask a question
with ask_page:
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    question = st.text_input("Ask anything about the stations", disabled=not has_key,
                             placeholder="Which station in Camden should we fix first?")
    if not has_key:
        st.info("Free questions need an AI key, which is not set up here. The examples below work without it.")
    example = st.pills("Or try one of these", list(EXAMPLES))

    sql = table = sentence = None
    try:
        if question:
            with st.spinner("Looking it up"):
                sql, table = ask(question, DATABASE)
                if sql is None:
                    st.warning("The data cannot answer that question.")
                else:
                    sentence = explain(question, table)
        elif example:
            sql, table = EXAMPLES[example], get(EXAMPLES[example])
    except Exception as error:
        st.error("That did not work. Try asking in another way.")
        st.caption(str(error))

    if table is not None:
        if sentence:
            st.subheader(sentence)
        st.dataframe(table, hide_index=True, width="stretch")
        with st.expander("Show how the answer was found"):
            st.code(sql, language="sql")
