# Plan recruitment

The **Plan** page estimates how many participants the analysis in your protocol needs, from
assumptions you enter. When it can't support a combination, it says why instead of giving a number.
It needs an applied protocol.

![Plan page showing recruitment assumptions for the synthetic example](../assets/screens/plan.webp)

## Estimate recruitment

1. Choose the **Measure**. Plan for the main one, which stands first.
2. Enter the **Effect to detect**, the smallest difference that would matter to you, and the spread.
   Take the spread from a pilot or from a paper with the same measure. For a question with two answers,
   enter the share of people you expect to say yes in each condition.
3. Set the **Target power** and the **Expected dropout**. The number of participants you plan to recruit
   comes from the protocol.
4. Choose **Calculate and save plan**.

**More…** has the distribution you expect (log-normal for completion times, ordinal for rating scales), the
significance level, and the period and order effects when everyone does both conditions.

The result leads with **Recruit N participants**, and says whether the number in your protocol is enough
after the dropout. If it isn't, it says which difference that number could still show. **How this was
calculated** has the method, its limits and the smallest effect each number of people could detect.

With an uneven period or order effect, a test can find a difference in many studies where there is none.
Plan then says **No sample size can be reported** or **Can't tell**.

A plan belongs to the protocol it was made for. If that changes, calculate again.

### If that is too many

These make the number smaller without making the study worse:

- **Let everyone do both conditions**, if one doesn't spoil the other. Two groups of people take about
  four times as many as one group that does both.
- **Give each person more than one task per condition.** The analysis uses each person's mean, which
  varies less than a single time.
- **Leave out a condition or a factor** that your question can do without.
- **Rest the conclusion on the difference itself**, not on whether it depends on something else.

If the number stays too large, run the people you can reach and say so. Don't raise the effect until the
number fits: the study would miss the difference you care about. Don't add people until a result turns
significant: that finds differences by chance.

### Three or more conditions

Every pair of conditions is a comparison of its own, and Plan corrects for that as the analysis does. Enter
the smallest difference between any two conditions that matters. For a medium difference (d = 0.5), that is
about 38 participants who do two conditions, 48 who do three and 56 who do four.

### Two factors

**What to show** is the question the number is for: your [main question](manual-entry.md#main-question), if the
protocol names one.

- **The difference one factor makes:** the smallest difference that matters, on average over the other
  factor. A medium one takes about 34 participants as the main question, and 48 if all three answers count
  alike.
- **Whether one factor changes the other’s effect:** the smallest change of that difference that matters. If
  long pages cost 5 minutes more with the old layout and 2 with the new one, the change is 3. The same number
  of minutes takes about four times as many participants here, because a difference between two differences
  varies twice as much.

When the second factor is groups of people, the second choice is **Whether one group changes more**.

### One condition, or measures related to each other

With one condition there is no difference to detect, so Plan shows how precisely your participants describe a
pass rate. If the study [relates its measures](manual-entry.md#relate-measures-to-each-other), it says how strong
a relation they can show.

## Estimate the spread from pilots

Mark at least two real sessions as pilots on [Run](sessions.md#decide-whether-it-counts), then choose **Estimate SD
from N pilot sessions**. The plan is calculated again with their spread, and shows how many you would recruit
across its uncertainty. With fewer than 8 pilot participants that is too wide to rely on.

## AI access in control conditions

A warning above the numbers means that nothing in the protocol could show whether a condition without AI
stayed so: the screen isn't recorded, and the [AI rules](manual-entry.md#ai-rules) are missing or checked in
a way that can't see it. To see what a few people who used AI anyway would do to your result, a
between-subjects study has [Non-compliance sensitivity](non-compliance.md) below the plan.

The numerical checks behind the planner are in the [planner guide](../develop/planner.md).

## Next steps

- [Non-compliance sensitivity](non-compliance.md)
- [Create participant links](participants.md)
