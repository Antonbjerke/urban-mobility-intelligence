"""Dashboard with one view per stakeholder.

    streamlit run dashboard/app.py

Uses the first one that exists: data/bikes.duckdb (everything), data/summary.duckdb
(only the summary tables) or data/demo.duckdb (simulated).
"""
import os
import sys

import altair as alt
import streamlit as st

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "src"))
import config
from ask import ask, open_locked

BLUE, RED = "#2a78d6", "#d03b3b"
# First choice: the full database. Then the small export, then the demo.
CHOICES = [config.DATABASE, config.SUMMARY_DATABASE, "data/demo.duckdb"]
DATABASE = next((path for path in CHOICES if os.path.exists(path)), CHOICES[-1])

st.set_page_config(page_title="London bike hire: lost revenue", layout="wide")


@st.cache_data
def query(sql, parameters=None, built=None):
    """'built' is the time of the last build, so new data empties the cache."""
    db = open_locked(DATABASE)
    try:
        return db.execute(sql, parameters or []).df()
    finally:
        db.close()


def get(sql, parameters=None):
    return query(sql, parameters, os.path.getmtime(DATABASE))


if not os.path.exists(DATABASE):
    st.error("No database yet. Run: python src/build_database.py")
    st.stop()

info = get("SELECT * FROM build_info").iloc[0]
total = get("""
    SELECT SUM(lost_gbp_week) AS high, SUM(lost_gbp_week_min) AS low, SUM(lost_trips_week) AS trips,
           SUM(blocked_returns_week) AS blocked,
           SUM(lost_gbp_week) FILTER (loss_rank <= 20) / SUM(lost_gbp_week) AS top20
    FROM station_summary""").iloc[0]

st.title("Where London's bike hire loses money")
if info.is_demo:
    st.warning("Demo: stations and journeys are real, but bike availability is simulated.")
st.write(f"Empty stations cost an estimated **£{total.low:,.0f} to £{total.high:,.0f} a week**. "
         f"The 20 worst stations stand for {total.top20:.0%} of it.")
st.caption(f"Availability {info.from_date:%d %b %Y} to {info.to_date:%d %b %Y}. "
           f"Low: customers walk up to {config.WALK_METRES} m to another station. High: they give up.")

operations, borough_view, station_view, assistant = st.tabs(
    ["Operations", "Borough leads", "Station managers", "Ask a question"])

# ---------------------------------------------------------------- Operations
with operations:
    a, b, c = st.columns(3)
    a.metric("Lost revenue per week, high", f"£{total.high:,.0f}")
    b.metric("Lost trips per week", f"{total.trips:,.0f}")
    c.metric("Returns that met a full station, per week", f"{total.blocked:,.0f}")

    day_type = st.radio("Day", ["weekday", "weekend"], horizontal=True)
    st.subheader("Where to send the vans first")
    st.dataframe(
        get("""SELECT priority, name AS station, borough, from_hour AS be_there_by, bikes_to_bring,
                      take_from, round(take_from_metres) AS metres_away,
                      empty_share * 100 AS empty_pct, lost_gbp AS lost_per_day
               FROM van_list WHERE day_type = ? AND priority <= 20 ORDER BY priority""", [day_type]),
        hide_index=True, width="stretch",
        column_config={
            "priority": "Priority", "station": "Station", "borough": "Borough",
            "take_from": "Take bikes from",
            "metres_away": st.column_config.NumberColumn("Distance", format="%d m"),
            "be_there_by": st.column_config.NumberColumn("Be there by", format="%d:00"),
            "bikes_to_bring": "Bikes",
            "empty_pct": st.column_config.NumberColumn("Time empty", format="%.0f%%"),
            "lost_per_day": st.column_config.NumberColumn("Lost per day", format="£%.2f"),
        })

    st.subheader("Lost revenue by station")
    points = get("SELECT lat, lon, lost_gbp_week * 2 + 15 AS size FROM station_summary WHERE lost_gbp_week > 1")
    st.map(points, size="size", color="#d03b3b88", zoom=11)

# ---------------------------------------------------------------- Borough leads
with borough_view:
    boroughs = get("SELECT * FROM borough_summary ORDER BY lost_gbp_week DESC")
    st.altair_chart(
        alt.Chart(boroughs).mark_bar(color=BLUE, cornerRadiusEnd=4).encode(
            x=alt.X("lost_gbp_week:Q", title="Lost per week (£, high estimate)"),
            y=alt.Y("borough:N", sort="-x", title=None, axis=alt.Axis(labelLimit=220)),
            tooltip=["borough", "stations", alt.Tooltip("lost_gbp_week:Q", format=",.0f"),
                     alt.Tooltip("loss_rate:Q", format=".1%"), "worst_station"]),
        width="stretch")

    chosen = st.selectbox("Borough", boroughs["borough"])
    st.dataframe(
        get("""SELECT loss_rank_borough AS rank, name, zone, trips_week, revenue_week, lost_gbp_week,
                      empty_hours_day, full_hours_day, worst_hour
               FROM station_summary WHERE borough = ? ORDER BY rank""", [chosen]),
        hide_index=True, width="stretch",
        column_config={
            "rank": "Rank", "name": "Station", "zone": "Zone",
            "trips_week": st.column_config.NumberColumn("Trips/week", format="%.0f"),
            "revenue_week": st.column_config.NumberColumn("Revenue/week", format="£%.0f"),
            "lost_gbp_week": st.column_config.NumberColumn("Lost/week", format="£%.0f"),
            "empty_hours_day": st.column_config.NumberColumn("Hours empty/day", format="%.1f"),
            "full_hours_day": st.column_config.NumberColumn("Hours full/day", format="%.1f"),
            "worst_hour": st.column_config.NumberColumn("Worst hour", format="%d:00"),
        })

    st.subheader("Do central stations run empty earlier than outer ones?")
    st.altair_chart(
        alt.Chart(get("SELECT * FROM zone_hour WHERE day_type = 'weekday'")).mark_line(strokeWidth=2).encode(
            x=alt.X("hour:Q", title="Hour of day, weekdays"),
            y=alt.Y("empty_share:Q", title="Share of time empty", axis=alt.Axis(format="%")),
            color=alt.Color("zone:N", title="Zone",
                            scale=alt.Scale(domain=["central", "inner", "outer"],
                                            range=["#2a78d6", "#eb6834", "#1baf7a"])),
            tooltip=["zone", "hour", alt.Tooltip("empty_share:Q", format=".1%")]),
        width="stretch")

# ---------------------------------------------------------------- Station managers
with station_view:
    stations = get("SELECT station_id, name FROM station_summary ORDER BY loss_rank")
    name = st.selectbox("Station", stations["name"])
    station_id = int(stations.loc[stations["name"] == name, "station_id"].iloc[0])
    row = get("SELECT * FROM station_summary WHERE station_id = ?", [station_id]).iloc[0]

    a, b, c, d = st.columns(4)
    a.metric("Trips per week", f"{row.trips_week:,.0f}")
    b.metric("Revenue per week", f"£{row.revenue_week:,.0f}")
    c.metric("Lost trips per week", f"{row.lost_trips_week:,.0f}")
    d.metric("Empty per day", f"{row.empty_hours_day:.1f} h")

    hours = get("SELECT * FROM lost_hour WHERE station_id = ? AND day_type = 'weekday' ORDER BY hour", [station_id])
    left, right = st.columns(2)
    with left:
        st.subheader("Normal trips per hour, weekdays")
        st.altair_chart(alt.Chart(hours).mark_bar(color=BLUE, cornerRadiusEnd=4).encode(
            x=alt.X("hour:O", title=None), y=alt.Y("trips_out:Q", title=None),
            tooltip=["hour", alt.Tooltip("trips_out:Q", format=".1f")]), width="stretch")
    with right:
        st.subheader("Share of time empty, weekdays")
        st.altair_chart(alt.Chart(hours).mark_bar(color=RED, cornerRadiusEnd=4).encode(
            x=alt.X("hour:O", title=None), y=alt.Y("empty_share:Q", title=None, axis=alt.Axis(format="%")),
            tooltip=["hour", alt.Tooltip("empty_share:Q", format=".0%")]), width="stretch")

    st.subheader("Trips per day")
    days = get("""SELECT day, trips - ebike_trips AS classic, ebike_trips AS ebike
                  FROM trips_day WHERE station_id = ? ORDER BY day""", [station_id])
    st.altair_chart(
        alt.Chart(days.melt("day", var_name="bike", value_name="trips")).mark_bar().encode(
            x=alt.X("day:T", title=None), y=alt.Y("trips:Q", title=None),
            color=alt.Color("bike:N", title="Bike type",
                            scale=alt.Scale(domain=["classic", "ebike"], range=["#2a78d6", "#eb6834"])),
            tooltip=["day:T", "bike", "trips"]),
        width="stretch")

# ---------------------------------------------------------------- AI assistant
with assistant:
    st.write("Ask in plain English. The assistant writes SQL, runs it on the database and shows both.")
    question = st.text_input("Question", placeholder="Which station in Camden loses the most money?")
    if question and not os.environ.get("ANTHROPIC_API_KEY"):
        st.info("Set ANTHROPIC_API_KEY in the terminal before starting the dashboard to use the assistant.")
    elif question:
        try:
            with st.spinner("Writing SQL"):
                sql, table = ask(question, DATABASE)
            if sql is None:
                st.warning("That question cannot be answered from this data.")
            else:
                st.dataframe(table, hide_index=True)
                st.code(sql, language="sql")
        except Exception as error:
            st.error(f"The question could not be answered: {error}")
