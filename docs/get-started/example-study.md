# Explore the example study

The example is a finished study you can read tab by tab before you design your
own. It is a within-subjects comparison of debugging with and without Copilot,
with a saved recruitment plan, 26 participant links and 25 simulated sessions.
The papers it cites are real. Every session is synthetic, so nothing in it is a finding.

Start it in a terminal with `studyloop example` ([Install StudyLoop](index.md)), then open
**Example: Copilot and bug fixing (synthetic data)** on the **Studies** page. It is deleted
when you stop it.

## What to look at

| Tab | What the example shows |
| --- | --- |
| **Protocol** | The applied protocol beside a short design conversation: the research question, a within-subjects design, 26 planned participants, two conditions and the outcome measures. **Review protocol** shows it in plain words |
| **Literature** | The four papers the design rests on, each tied to the research question or measure it supports, and five related studies under **Related**. The papers are real. See [Literature](../platform/library.md) |
| **Plan** | A saved recruitment plan: 26 people are enough if a difference of three minutes matters. See [Plan recruitment](../platform/planning.md) |
| **Run** | The study's 52 sessions: 26 participants, two sessions each, 25 recorded and three that need a look, with gaps in a recording and an AI-use signal in a session without AI. The links are illustrative and cannot connect an editor, and **Import recordings…** and **Create participant links** are greyed out. You can decide which sessions count, as in your own study |
| **Data** | The 25 simulated sessions compared by condition, with the planned analysis |

!!! warning "Example data is not a finding"
    Everything you export from this study says that it is synthetic, and every row
    is marked. Simulated sessions exist only here: no other study can hold one.

## Things to try

1. On **Data**, choose a measure, then **Show results**. See
   [Read the results](../platform/data.md#read-the-results).
2. On **Run**, choose **3 need a look** to go through the sessions with a problem, and see
   on the timeline where events are missing. See [Review sessions](../platform/sessions.md).
3. The first of them worked without AI. Read why it is listed. See
   [Sessions without AI](../platform/control-arm-review.md).
4. Choose **Export**, then **Data (.zip)**, and run its `notebook.ipynb`: the 25 sessions and the
   planned analysis, as your own study's will be. See
   [Download the records](../platform/data.md#download-the-records).
5. Create a separate study and [enter the protocol details directly](../platform/manual-entry.md)
   to see how a draft is reviewed and applied.

## Next steps

- [Your first study](first-study.md)
- [Design a study](../platform/index.md)
