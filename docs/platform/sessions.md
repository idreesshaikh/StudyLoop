# Review sessions

The **Run** tab is also where you look at each session and decide whether it counts.
Sessions come from [participants' links](participants.md), or from StudyGaze when you
[import its recordings](#import-recordings). Choose a session in the [list](participants.md#the-studys-sessions) and it opens beside it.

![Run tab showing the study's sessions and one of them open](../assets/screens/run.webp)

## See what needs a look

The line under the page's title says how many sessions **need a look**, and each of them
has a warning sign in the list. Choose the line to go through them one after the other.

A session needs a look when:

- something is wrong with the recording: a gap, missing events, no recorded end, no data
  from a recorder the study needs, events from another task, gaze outside the limits a
  StudyGaze study sets for data loss and accuracy, or nothing for a measure you planned,
  such as no web page of the study;
- the participant missed an attention check of a [questionnaire](questionnaires.md), by a wrong
  answer or none, or the recording is shorter than a quarter of the time the task is planned
  to take, unless the study measures that time;
- its condition works without AI, and the recording points to AI use or couldn't be
  checked in full. See [Sessions without AI](control-arm-review.md).

The sign goes away when you decide on the session. A pilot keeps its sign until you do,
because problems are what pilots are for.

## Look at a session

What is wrong stands in red under the participant's ID. The **Timeline** has one row per
recorder on one clock: a bar is taller when more happened, and events with a problem are red.
**AI use** is the last row, and the only one with dots. The number on the right counts each
row's events, and pointing at the timeline names what is there. **All events** lists every
event, when VS Code was closed for a while and when the computer's clock changed.

A session from StudyGaze also shows how much gaze was lost, the accuracy before and after, and
its fixations.

Below it are the reasons to look, in words. For a session without AI, **What the recording
can't see** says what the check for AI use misses.

If events never arrived, StudyCode still has them on the participant's computer.
**Import file…** adds the ones that are missing, and **Where is it?** says where the
participant finds the file.

## Decide whether it counts

Under the timeline, set **In the analysis**:

| Choice | What happens |
| --- | --- |
| **Undecided** | Where every session starts. It counts until you decide otherwise |
| **Include** | It counts, and you have looked at it |
| **Exclude** | It stays in exports, marked, and is left out of the analysis. Sessions excluded in StudyGaze start here, with the reason given there |
| **Pilot** | It stays in exports, marked, and is left out of the analysis. [Plan can estimate the spread](planning.md#estimate-the-spread-from-pilots) from it. Sessions recorded with a pilot link, or as a pilot in StudyGaze, start here |

Write a **Reason**, then choose **Save decision**. Each decision keeps its date, and
earlier ones stay in the history. With sign-in off, the recorded name is `local`.

Set your exclusion rules in the protocol before you collect data, and decide by them,
not by the result. StudyLoop never excludes a session by itself.

A decision is about one session. If the participant has others that still count, the page says
so under your decision, and **Exclude them too** leaves them out for the same reason.

If you already looked at [results](data.md#read-the-results), Data says that they are out of
date. **Update results** computes them again without the session.

## When somebody withdraws

What you do depends on what your consent form promises.

- **They only want to stop.** Exclude their sessions, with the reason. They no longer count,
  but what they answered stays in StudyLoop and in every export, marked as excluded.
- **They want their data deleted.** Open one of their sessions, choose the **…** menu, then
  **Delete all data…**. Every session and answer of theirs is deleted, and so is what you wrote
  about them. It can't be undone.

After a deletion the list says **Data deleted**, and the participant flow in your exports
counts them. Their link stops working, and StudyLoop refuses their data if it arrives late or is
imported again. StudyLoop gives their ID to nobody else. StudyGaze does, once their recordings
are gone from it; what is recorded under the ID after the deletion counts as someone new.

StudyLoop can't reach copies elsewhere. Delete these yourself:

- their recordings in StudyGaze, which hold the video;
- files you downloaded from **Export** before, and backups;
- StudyCode's own file on the participant's computer.

If someone may withdraw later, say in the consent form until when. Results you have published
stay as they are.

## Import recordings

**Import recordings…** adds data that didn't arrive by itself. You can choose several
files at once, and importing a file twice is safe.

- **A participant's StudyCode file** (`.jsonl`) fills in events that never arrived.
- **Sessions from StudyGaze** (`.json`) only reach StudyLoop this way. In StudyGaze, choose
  **Export for StudyLoop…** in the menu under the study's name
  ([Record with StudyGaze](record-with-studygaze.md)). Participants
  who are new here join the study, unless StudyLoop gives them a link or draws their condition:
  then [add them first](participants.md). A newer export replaces the older one, but
  never a decision you saved here.
  Simulated sessions are left out, and StudyLoop says so.

A StudyGaze session is listed beside StudyCode's session of the same work. The two count
once in the participant flow, but you decide on each separately: to leave the work out,
exclude both.

## Next steps

- [Sessions without AI](control-arm-review.md)
- [Compare measurements and export](data.md)
