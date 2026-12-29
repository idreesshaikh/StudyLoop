# Participant links

In a study recorded in VS Code, participants join with a link from the **Run** page. They
open it in VS Code with [StudyCode](../extension/index.md), and their sessions appear here
while they run. A study recorded only with StudyGaze needs no links: see
[Record with StudyGaze](record-with-studygaze.md).

![Run tab showing the study's sessions and one of them open](../assets/screens/run.webp)

## The study's sessions

The list on the left has every session the study plans, in order. Choose one to open it on the right: what
was recorded and [whether it counts](sessions.md), or the invitation to send if it hasn't started.

A session that is running says **Receiving data**, or **Nothing received since** and the time once 30 seconds
pass without any.

## Create links

Choose **Create participant links**:

| Field | What to choose |
| --- | --- |
| **How many** | From 1 to 100. Participant IDs continue in order: P01, P02, and so on |
| **This is a pilot** | For people who try the study out. They get IDs from P901, so the study itself still starts at P01 with a balanced order, and their sessions stay out of the analysis |
| **Link type** | Offered only when each participant has one session. **Per participant**: can be used again. **Per session**: works once |
| **Study folder** | The task folder StudyCode opens after consent. See [Give participants StudyCode](give-participants-studycode.md#the-study-folder) |

**Copy invitation** gives you a message you can send as it is: how to install the extension, the personal
link, and what to do if the link does nothing. It never names the condition. **Copy all** and **Download CSV**
have all of them. Links expire after 30 days.

Run a small pilot with a few people first.

## Who gets which condition

The protocol assigns conditions, and StudyCode never shows participants theirs.

- **Within-subjects:** everyone does every condition. In a balanced order, each condition comes in each
  position equally often and follows each other one equally often. The order of the tasks is balanced
  separately.
- **Between-subjects:** each new link gets a condition drawn at random and keeps it. StudyGaze, without links,
  draws in blocks: with two conditions, P01 and P02 get one of each, then P03 and P04.
- **Existing groups:** you choose the group when you create the links, so make one batch for each. StudyGaze
  asks for it.
- **Two factors with groups of people:** each participant does both levels of the first factor, in an order
  that alternates by their number. When people belong to the groups already, number each group in a row, such
  as novices P01 to P30 and experts P31 to P60. Then both orders come equally often in each group.

The analysis averages a participant's sessions in a condition before it compares conditions.

!!! note "Protocols from before version 7"
    Versions 1 to 6 keep the simpler rotation they were written with, so their
    participants' orders don't change.

## One participant's link

**⋯** beside the participant's ID has the link alone, **Open in VS Code on this computer** to try it yourself,
and **What this link captures**. **Revoke link…** stops it for good.

To change what StudyCode records, choose **Capture for new links…** in **⋯** beside **Create participant
links**. Links you already created keep their settings, so a participant's sessions record what they consented
to.

### When someone drops out

In a balanced study, a dropout leaves a gap: their order now has one person fewer. Open one of their sessions
and choose **⋯**, then **Replace participant…**. A new participant gets the same conditions and tasks in the
same order. Their ID can skip ahead, for example from P06 to P10, because an ID also decides the order. The data
already recorded stays in the study.

If nobody takes their place, choose **Revoke link…**, or in a study recorded only with StudyGaze **Mark as
dropped out…**. In a between-subjects study, create a new link instead.

## Next steps

- [Give participants StudyCode](give-participants-studycode.md)
- [Review sessions](sessions.md)
