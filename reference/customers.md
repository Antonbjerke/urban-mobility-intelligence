# Do customers go on to the next station?

The estimate of lost trips depends on what a customer does at an empty station, and nobody can see that. The middle estimate rests on a [study of bike hire in Paris](https://doi.org/10.1287/mnsc.2019.3407), but the study measured the walk to a station, not the walk on from an empty one. This page shows how the collected data was used to check it. The code is `src/check_giving_up.py`.

## The idea

If customers go on, the stations around must start to lend out more bikes than normal at the moment a station runs out. So for every moment a station A is empty:

```
extra bikes       = bikes that leave another station B in the next five minutes
                    - what normally leaves B in the same hour and day type
share who went on = extra bikes / customers who normally come to A in five minutes
```

Only moments when A is the only empty station nearby are used. Otherwise B also gets other stations' customers. That leaves 4,078 customers, 15% of those who met an empty station in the period.

## Three things that should be true, and are

**It starts when the station runs out.** Stations too far away to walk to are measured in the same way, to see how much busier the whole area is.

| Extra bikes lent out, in percent of the empty station's customers | Half hour before | Half hour after | All the time it is empty |
|---|---|---|---|
| The nearest station with a bike | 11% | 30% | 27% |
| All stations within 515 metres | 25% | 56% | 48% |
| As many stations 700 to 1,200 metres away | 11% | 2% | 5% |
| **Customers who go on** (around minus far away) | 14% | 54% | **43%** |
| 95% interval | 5 to 23% | 41 to 67% | 33 to 52% |

**The closest stations lend out most.**

| Distance from the empty station | Extra bikes per station in 100 periods of five minutes |
|---|---|
| 0 to 150 metres | 9.9 |
| 150 to 250 metres | 4.8 |
| 250 to 350 metres | 2.5 |
| 350 to 450 metres | 1.8 |
| Beyond 450 metres | 0 |

**It is not just a busy area.** If the whole area is busy when a station runs out, the others lend out more bikes anyway. So the same is measured at moments when a station lost bikes just as fast in the last half hour, at the same time of day, but still had at least five left. Then the stations around lend out only 4% more (-2 to 10%), not 54%.

The script was also run on the demo data, which replays old journeys, so nobody in it can react to an empty station. Two runs found 6% and 10%, and zero is inside both intervals.

## What it means for the estimate

Fewer customers go on than the Paris rate assumes, and the distance matters less:

| Distance to the nearest bike | Go on, measured | Go on, Paris rate |
|---|---|---|
| 0 to 200 metres | 48% | 76% |
| 200 to 300 metres | 38% | 52% |
| 300 to 515 metres | 42% | 28% |
| All | 43% | 55% |

- With 43% the loss is about 5,100 trips a week instead of 4,100 (4,300 to 6,000 with the interval above). To get there, 12% are counted as giving up at once, however near the next bike is, and the Paris rate is added to that.
- If only the nearest station counts, 27% go on and the loss is about 6,500.
- If the distance did not matter at all, the total would be about the same, but only 10 of the 20 worst stations would stay among the 20 worst, and Waterloo Station 3 would be number one. So the total is safer than the order of the stations.

## How large must a trial be?

Pointing to the nearest bike could get more customers to go on. The obvious trial is to put signs at some stations, leave similar ones without, let the signs change place after half the time, and count the hires at the station that each sign points to. Before recommending that, I played it 1,000 times on the collected weeks. There were no signs, so every difference it finds is chance.

| Trial on the street | How many more customers must go on before it can be seen |
|---|---|
| 20 stations, 4 weeks | 24 percentage points |
| 80 stations, 8 weeks | 12 percentage points |
| 240 stations, 12 weeks | 8 percentage points |
| **If a sign gets 1 in 10 of those who give up** | **6 percentage points** |

"Seen" means that a real effect is found four times out of five, with a false alarm one time out of twenty.

So even the largest trial would probably find nothing, also if the signs work. Other customers come and go at the same stations all the time, and they hide the effect.

In TfL's app every customer is seen. Show the nearest bike to a random half of the customers who open an empty station, show the other half what they see today, and count how many in each half hire a bike within ten minutes. Then about 1,200 customers in each half are enough.

## Why the Paris rate is still used

The rule was decided before the real data was measured, so that the answer could not be picked afterwards. The Paris rate stays if it is between the two answers (nearest station only, and all stations around), or within 15 percentage points of one of them. It is 12 points from the second.

Two things to know about that rule:

- It is the second one. The [first rule](https://github.com/Antonbjerke/urban-mobility-intelligence/commit/d7ccfd1) only looked at the nearest station, and by that rule the Paris rate would have been dropped. It was [widened](https://github.com/Antonbjerke/urban-mobility-intelligence/commit/6a0bd5b) three hours later, still before the data was measured, because a customer can choose any station around.
- It is generous. That is why the README shows both numbers.

The method was improved twice after the first run. The first version counted a station several times when it was near several empty ones, and found 71%. When that was fixed it was 48%, and when moments with several empty stations were left out it was 43%. The rule gave the same answer every time.
