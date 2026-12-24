# YouTube results and suggested release times and days

> **On hold on 2026-12-24.** Section III.E.4.h of YouTube's developer policies bars making new or derived
> metrics from its numbers without approval, which covers both the averages (the bars) and the suggestions
> in part 2. Part 1 is built, and shows only on the app's own computer (III.E.3.b).

Status: **approved on 2026-12-24.** Nothing here is built yet. It follows the release that adds
sending to YouTube (#30).

Marks: **[Asked]** the user asked for it or decided it. **[Proposed]** a call made while writing
this; change any of them. **[Check]** must be confirmed before the part that depends on it is built.

## Why

People send clips and sermons from the app but have to open YouTube Studio to see how they did, and
they guess when to release the next one. They want views and engagement in the app, and a suggested
release time and day of the week when the channel's own past shows one [Asked].

**Success:** a media volunteer opens one page and sees how last week's clips did. If one time or day
really does better on their channel, the app says so, with the numbers, while they schedule.

**It fails, even if it works, when:** it suggests a time or day that is only luck; it hides how few videos
a suggestion rests on; it changes a release time or date by itself; missing numbers look like zeros.

**Not in this work:** advice on titles, topics or length; combined "day and time" advice; charts of views over
time; other platforms; exporting numbers; changing a release already scheduled.

## Approaches

| Way | Trade-off |
|---|---|
| **1. Plain code that averages and compares** | Right every time, testable, and can show its numbers. **Picked** |
| 2. The local AI model | Can get sums wrong and sound sure of a pattern that isn't there; not on every computer |
| 3. A published "best time to post" list | Works from day one, but the lists disagree and none is about this church |

**What it learns from:** the whole channel [Asked], not only videos sent from this app. That gives an
answer much sooner. The list of videos shows only those sent from this app.

## What it looks like

Numbers in the pictures are made up.

![The results page](images/youtube-results-page.png)
![Scheduling a clip, with suggestions and without](images/youtube-results-scheduling.png)

### The YouTube results page

A new menu entry, **YouTube results**, shown once a channel is connected.

- **Clips** and **Full sermons**, never mixed, each with two sets of bars: **Time of day**, in
  three-hour slots, and **Day of the week**. Each bar shows the average views in the first 7 days and
  how many videos that is. A slot or day with fewer than five videos says "3 videos, needs 5" and gets no bar.
- **Sent from this app:** each video, newest first, with its release time, first-7-day views, all
  views, likes, comments and **Open on YouTube**.
- A number that isn't known is "–", never 0: likes turned off, or the first week not finished
  ("ready Jan 1"). A video removed from YouTube says "Not on YouTube any more". One not released yet
  says "Scheduled". One sent to another channel is listed without numbers.
- **Refresh** asks YouTube again.

### While scheduling

Under the date and time, for clips and full sermons alike:

- **With a clear time:** "**Best time: 6–9 AM.** Clips released then averaged 240 views in their first
  7 days, against 128 for the next best, noon–3 PM (34 and 22 videos)." and **Use 7:00 AM**, which
  fills in the time and leaves the date alone.
- **With a clear day:** "**Best day: Tuesday.** 231 views on average, against 150 for the next best,
  Sunday (26 and 12 videos)." and **Use Tuesday, Dec 29**, which fills in the date and leaves the time
  alone.
- Nothing changes without a click, and the review step still shows the release date and time.
- **Without either:** "No clear best time or day yet." or "Not enough videos yet to suggest a time or
  day.", with a link to the results page.
- The suggestion loads by itself. The form never waits for it, and any trouble leaves it out.

## Which videos count, and how they are compared

- Public videos released in the last 12 months, the newest 200 at most [Proposed]. Private and
  unlisted ones, livestreams and premieres are left out.
- **Clip or sermon:** known for videos sent from this app. Otherwise by length: up to 3 minutes is a
  clip, 15 minutes or more is a sermon, and anything between is left out [Proposed].
- **Release time:** the time chosen in this app, or else YouTube's published time, in this computer's
  time zone with daylight saving. **[Check]** YouTube's published time must be the release, not the
  upload, for a video that was scheduled. If it isn't, scheduled videos from outside the app are
  left out.
- **First 7 days:** the release date and the six days after. YouTube Analytics counts whole days and
  has no hours, so an evening release gets a few hours less, all at the far end of the week. The rule
  below asks for a much bigger gap than that. Seven days always hold each weekday once, so days of the
  week compare fairly. A video counts once YouTube has all seven days, which
  is 2–3 days after they end.

### When it may suggest a time or a day

Times and days are checked separately, and either can be suggested without the other. A combined grid
("Tuesday mornings") would split a channel's videos 56 ways, so the app never claims one. For each of
the two, all of these must hold [Proposed]:

1. At least two slots, or two days, have five or more videos.
2. The best one's average is at least 25% above the next best.
3. It is still ahead without its single most-watched video.
4. **It is unlikely to be luck, and isn't the other one in disguise.** Shuffle the days many times,
   but only among videos released in the same time slot; for times, only among videos released on the
   same day. A gap this big may turn up in at most 1 in 40 shuffles. That is 1 in 40 and not 1 in 20
   because there are two chances to be wrong. The shuffle always starts the same way, so the same
   numbers give the same answer.

If nearly all the morning clips went out on Tuesdays, nobody can tell which one helped. Rule 4 then
suggests neither, or only the one the numbers can support.

The rule was tried on simulated channels, 500 for each line, with videos spread over three time slots:

| Channel | Any wrong suggestion | Finds the real one |
|---|---|---|
| 40 videos on 3 days, timing makes no difference | 4% | – |
| 100 videos on 7 days, timing makes no difference | 5% | – |
| 40 videos on 3 days, one day does twice as well | 3% | 57% |
| 100 videos on 7 days, one day does twice as well | 2% | 56% |
| 150 videos on 7 days, one day does twice as well | 2% | 82% |
| 40 videos on 3 days, one time does twice as well | 4% | 60% |
| 100 videos on 7 days, one time does twice as well | 2% | 97% |

**Why shuffle only within the same slot:** when mornings really did twice as well and most of them fell
on one day, a plain shuffle credited that day by mistake on 31% of channels with 40 videos on 3 days,
and 67% with 100. Shuffling within the slot brought both down to 3%.

**The price is patience,** more so for days, because there are seven of them. A church that always
releases on the same two days can only learn which of those two is better. Many will see "No clear
best time or day yet" for a good while, and that is the honest answer. The simulation used one made-up
spread of views; the build repeats it as a test.

**The time it offers** is the one used most in that slot, to the nearest half hour. **The day it
offers** is the next one on or after the date in the form that can still be scheduled.

Past videos can't prove that the time or day is the cause: a church may release its best clips in the
morning. So it says what the videos averaged and never promises more views.

## Getting the numbers

- **Views, likes and comments** come from the YouTube Data API, up to 50 videos a request.
- **First-7-day views** come from the YouTube Analytics API, one request for each release date.
- **Permission:** Google's own descriptions of both list `youtube.readonly`, which the app already
  has, so nobody should have to connect again. **[Check]** with a real channel.
- **YouTube Analytics has to be turned on** in the church's Google project. Settings gets that step.
  Until then the page shows everything else and says how to turn it on.
- **Only when someone opens the page or the schedule form**, and never in the background. Numbers are
  kept in memory for 6 hours and gone when the app closes [Proposed]. Nothing is added to the
  database, config or logs.
- No connection, a daily limit or an ended sign-in shows a plain message. The list of sent videos
  still appears.
- Only video IDs and dates go to YouTube. This changes nothing on the channel, and rule 4 of
  `CLAUDE.md` stands: sending still needs a person to confirm each video.

## YouTube's rules **[Check]**

YouTube limits what apps may do with its numbers. From search summaries, not the full text, which
couldn't be opened while writing this:

- Averages of real numbers, lists sorted by views, and graphs appear in its guide as acceptable.
- New scores and "derived" metrics need YouTube's approval, and so does keeping statistics for longer
  than 30 days. This design keeps none.
- Nothing was found on suggesting a release time or day.

**Someone reads the [developer policies](https://developers.google.com/youtube/terms/developer-policies)
(section III.E.4) and the
[derived metrics policy](https://developers.google.com/youtube/terms/derived-metrics-policy) before
part 2 is built.** If suggestions aren't allowed, part 2 keeps the bars and leaves the suggestions out.

## Two parts, two pull requests

1. **Results:** the page with the videos sent from this app, their numbers, and the setup step.
2. **Release times and days:** the bars and the suggestions, after both checks above pass.

## Testing

- YouTube is a stand-in in every automated test, as now: no network in CI.
- Counting: slot edges, daylight saving, the 7-day window, clip and sermon lengths, livestreams,
  missing numbers, removed videos, more than 50 videos.
- Suggesting: each of the four rules on its own, for times and for days; mornings that all fall on
  Tuesdays; the simulation above, with a fixed start; the same
  numbers always give the same answer.
- Pages: 375 and 1280 wide, light and dark. The form still works when YouTube doesn't answer.
- By hand, with a real channel: the numbers match YouTube Studio; a scheduled video's published time;
  the message when YouTube Analytics is off.

## Also changes

`ROADMAP.md`, `README.md`, the changelog and the YouTube setup guide. No prompt, ranking or validator
changes, so no eval run.
