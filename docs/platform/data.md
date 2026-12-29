# Compare measurements and export

The **Data** tab shows each measure by condition and, when you ask, the results of the
analysis you planned. Which sessions count is decided on [Run](sessions.md).

![Data tab showing a measurement compared between two conditions](../assets/screens/data.webp)

**Measure** lists the measures in your protocol first, then whatever else was recorded, such as
people's age from a questionnaire. One point is one session, a thick line marks the median, and
the box holds the middle half. Where each person has one value in each condition, a thin line
joins the two, so you see whether the change is the same for everyone
([Weissgerber et al., 2015](https://doi.org/10.1371/journal.pbio.1002128)). **Table** has every
value.

In a study with one condition, **Shown** divides the chart by
[place](record-with-studygaze.md#record-in-several-places), language or an answer. That is for
looking: the planned analysis stays the one in your protocol.

## Check that every session is complete

If some sessions lack something the measure needs, StudyLoop says so beside the chart, with what
to do about each. Pilots are checked too, so look here after a rehearsal. A session with a problem
can still have a value: whether it counts is [your decision](sessions.md).

## Read the results

**Analysis plan** lists the test for each measure, the **main measure** first. Your conclusion rests
on that one: with several measures, one can differ by chance. **Show results** runs the tests.
Wait until everyone has taken part, because looking first and then adding people makes a false finding
more likely ([Simmons et al., 2011](https://doi.org/10.1177/0956797611417632)).

Each result says:

- **Whether there is a clear difference**: a p-value below 0.05 after any correction.
- **How large it is, with a 95% interval**, in the unit of the measure. The interval holds the
  differences your data still allow. A wide one that includes zero means the study was too small to
  tell, not that there is no difference.
- **How many people** the test used, why anyone is missing, the p-value and the effect size.

Tests count people. A person's sessions in one condition are averaged, and each person counts once
per condition. The difference is the typical one (Hodges-Lehmann), so a few very slow people hardly
move it, and it can be a little off the difference between the medians in the chart.

| Study | Numbers and ratings | Questions with two answers |
| --- | --- | --- |
| Everyone does both conditions | Wilcoxon signed-rank | McNemar |
| Two separate groups | Mann-Whitney | Fisher's exact |
| Three or more conditions, everyone does all | Friedman | Cochran's Q |
| Three or more separate groups | Kruskal-Wallis | Chi-squared |

A protocol can name a t-test for the first row or the second instead. With three or more
conditions, every pair is compared below the first test, corrected with
[Holm's method](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/p.adjust.html). Small samples
get exact p-values. Intervals need at least 6 people who do both conditions, or 4 in each of two groups.

A session whose tests never pass has no time to first passing test. The report counts such sessions
for each condition: if one has more of them, the comparison can be biased.

### Results you judge yourself

A count that leaves no choice needs nothing more. For a judgement, such as whether a solution is good,
two things protect the result:

- **Someone who doesn't know the condition judges**, where that is possible. In 21 clinical
  trials that had both kinds of judges, those who knew the treatment overstated its effect: the odds
  ratio by 36% on average ([Hróbjartsson et al., 2012](https://doi.org/10.1136/bmj.e1119)).
- **A second person judges some of the sessions** without seeing your answers. Report how well you
  agree with a statistic that allows for chance, such as Cohen's kappa or an intraclass correlation
  ([Hallgren, 2012](https://doi.org/10.20982/tqmp.08.1.p023)).

To correct an entry, change it in StudyGaze, export the study there and import it again.

### Areas you drew

A session has one number for each area: the percentage of the looking that went there while the area
was on the screen. A session in which it isn't drawn has no value, which is not a zero.

An eye tracker can be off by a degree or more, so a small area misses some looks and picks up others.
**Export Study…** in StudyGaze has the time for the area made smaller and larger by the measured
error too, in `areas.csv`. If your result holds for only one of them, say so.

### Two factors

A study with two factors, such as two layouts on short and on long pages, gets three answers:

- whether one depends on the other: each person's difference between the layouts on short pages,
  against theirs on long pages;
- whether the layout matters, from each person's mean over both lengths;
- whether the length matters, in the same way.

If the second factor is groups of people, the first answer is whether one group changes more. If that
is a yes, the other two are true only on average.

If nothing differs, three answers still give a 14% chance of a false finding instead of 5%
([Cramer et al., 2016](https://doi.org/10.3758/s13423-015-0913-5)). So name one of them as the
[main question](manual-entry.md#main-question): it isn't corrected, and the other two are. Intervals are
never corrected, so a result can say **No clear difference once corrected for several** beside an
interval that leaves out zero.

StudyLoop doesn't use the aligned rank transform (ART), because in recent simulations it gave too many
false findings with skewed or unequal data
([Tsandilas and Casiez](https://statransform.github.io/jovi), under review).

### Studies that relate measures

A [correlational study](manual-entry.md#relate-measures-to-each-other) relates each other measure to
the main one with Spearman's rank correlation and a 95% interval
([Bonett and Wright, 2000](https://doi.org/10.1007/BF02294183)), corrected with Holm's method. Its rho
goes from −1 to 1; 0 means that the two don't go together. Look at the drawing before you believe a
number: a few unusual people, or two labs that differ, can make a relation.

### Studies with one condition

There is nothing to compare, so the report gives the median with a 95% interval, or the share who said
yes with its exact one.

### StudyGaze measures

**Time on task** runs from the start to the end of the recording, so start it when the participant
starts the task. With a measure from the eye tracker, the report also shows data loss and accuracy for
each condition, because worse tracking in one can look like a difference in gaze. A longer fixation
doesn't by itself mean more effort.

## Download the records

| **Export** | What you get |
| --- | --- |
| **Data (.zip)** | Start from `sessions.csv`: a row for each session with its participant, condition, order, task, your decision on it and each measured value, with a column for every score and answer of the [questionnaires](questionnaires.md). Beside it are the recorded events, a data dictionary, the design card and `notebook.ipynb`, a Jupyter notebook that runs the planned analysis |
| **Study file (.yaml)** | The protocol, for StudyGaze. With **New study → Start from a study file…** you or someone else can repeat or adapt the study; the new one leaves out your names and the ethics approval. If participants have links, export it again after you create some |
| **Preregistration draft (.md)** | See [below](#preregister-your-study) |
| **Replication kit (.tar.gz)** | Everything somebody needs to check your results: the design card, each protocol version, the data, and the report with a figure for each measure. It does not hold the task materials |
| **Design history (.json)** | The conversation, decisions and sources behind the protocol |

The **design card** describes the study for a reader: questions, conditions, tasks, measures with their
wording, sample size, your decisions on sessions, and the AI models the recordings name.

!!! warning "Review the data before you share it"
    Participant IDs replace names. File paths, code or conversation text may still
    identify someone.

### Preregister your study

The draft answers the questions of the OSF Preregistration (version 4) from your protocol and your
recruitment plan, and has a short AsPredicted version. A study with eye tracking also gets the questions
of OSF's form for it ([Jenke & Sullivan, 2024](https://doi.org/10.31234/osf.io/yvfeq)).

Download it before you add the first participant, answer the questions marked **Not recorded. Answer
this before you register.**, check the rest, then submit it at [OSF](https://osf.io/registries) or
[AsPredicted](https://aspredicted.org/). If the protocol changes later, the report says how many
sessions ran under each version. Report what you changed and why.

### Write the methods section

StudyGaze's **Export Study…** writes `methods.md`, a draft from what was recorded: the design, who came
when, what they were asked, the eye tracker with its accuracy, and the AI tools with their versions.
Brackets mark what only you know. For a study without StudyGaze, start from the design card in **Data**.

## Next steps

- [Review sessions](sessions.md)
