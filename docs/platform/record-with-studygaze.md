# Record with StudyGaze

StudyGaze is the recorder for studies in which the participant sits beside you: an app
that records the screen, eye movements if you have a tracker, and the questionnaires. A
study uses it unless its protocol records in [VS Code alone](participants.md). Nobody needs
a link.

New to StudyGaze? [Your first session](https://github.com/idreesshaikh/StudyLoop/blob/main/studygaze/docs/first-session.md) takes ten
minutes: an example to look at, then a short recording of your own.

With both apps on one computer, one button takes the study to StudyGaze and one brings the
sessions back. Otherwise both travel as a file.

## 1. Take the study to StudyGaze

1. [Install StudyGaze](https://github.com/idreesshaikh/StudyLoop/tree/main/studygaze#install) on the computer you record
   with. For eye tracking, choose **Add** once in its settings.
2. In the StudyLoop app, [apply the protocol](protocol-draft.md), open **Run** and choose
   **Record in StudyGaze**. The study opens there.
3. If the study uses ChatGPT, Claude or a website, connect Chrome once: in StudyGaze’s
   settings, **StudyBrowser** has the extension’s folder, which you load in
   `chrome://extensions` with Developer mode on, and the token for its options. The websites
   to record are under **Setup → Recorded**. ChatGPT and Claude are there already.

StudyGaze then has the conditions, the tasks, who does what in which order, what is
recorded and the questionnaires. Only pictures to show and what is recorded can still be
changed there. Everything else you change in StudyLoop, so that both always say the same:
apply the protocol again and choose **Record in StudyGaze** again. Sessions already recorded
keep the version they had.

**StudyGaze is on another computer, or you use StudyLoop in a browser?** **Run** then has
**Download study file** instead, and once there are sessions, **Export → Study file**. In
StudyGaze, choose **New Study from StudyLoop…** and that file, or **Import from StudyLoop…**
for a newer version of it.

## 2. Record

**New Session** in StudyGaze fills in who comes next, with their condition and task. The
button at the top right is always the next step. **Help → StudyGaze Help** explains a whole
session, from the calibration to the questionnaires. If your questionnaires are in several
languages, it also asks for the participant's.

Try the study with one or two people first and switch on **Pilot** for them. Pilots stay
out of the analysis.

If you planned results that you enter yourself, such as errors or a score, each finished session
has a box for them under **Results**, beside its video.

If you planned areas, **Areas → Draw** names them one after the other: on the **Pictures** page
when your study shows pictures, or beside a finished session's video. It says which ones aren't drawn yet.

## 3. Bring the sessions back

In StudyGaze, choose **Send to StudyLoop** in the menu under the study's name while
StudyLoop is open. For a study that came as a file, the menu has **Export for StudyLoop…**
instead: choose **Import recordings…** on **Run** and pick that file.

The sessions appear in the list on **Run**, and their measures under
[Data](data.md). Do it as often as you like, also in the middle of the study: what is there
already isn't added twice, a result you corrected is updated, and a decision you saved in
StudyLoop stays. The file holds measures, events and answers. The videos stay on the computer that recorded them.

## The list on Run

It has every planned participant from the start, with who does what in which order. Where
each participant works under one condition only, the list names it once they are recorded,
because StudyGaze gives it out, or asks for their group. With versions and groups of people,
it names the version from the start and the group once they are recorded.

If somebody drops out and nobody takes their place, open one of their sessions, choose
**⋯** and then **Mark as dropped out…**. Their other sessions are then no longer expected.

## Record in several places

Two labs, or two computers in one lab, can share a study:

1. Under **Edit details → Participants**, name the **Places**, one per line, such as two cities.
   Apply the protocol and give everyone the same study file. Each opens it in their own
   StudyGaze with **New Study from StudyLoop…**.
2. **New Session** asks for the place once and then keeps it. Each place has participant
   numbers of its own, so nobody has to agree on them: with 60 participants in two places, the
   first has P01 to P50 and the second P51 to P100. **Setup → Schedule** lists who is planned
   where, and each place goes through the balanced orders by itself.
3. Each lab exports its own sessions. Under **Import recordings…** you can choose all files
   at once. If two people were given the same number after all, the second one is left out and
   StudyLoop says so.

If the labs speak different languages, put them all into the
[questionnaires](questionnaires.md#several-languages). StudyGaze remembers the language as
well.

In a study with one condition, **Data** can divide each measure **By place**, and every session
names its place in `sessions.csv`. To test whether the labs differ, make them two conditions of a
study with **Existing groups**: StudyGaze then asks for each participant's group.

Each computer keeps a study folder of its own. Don't let two of them write in one shared folder.

## With StudyCode as well

A study can record in VS Code at the same time. Participants then
[join with a link](participants.md), and if each works under one condition, StudyLoop draws
it. Create the links before you download the study file, because it says who got which.

## From the terminal

StudyTrace is the same recorder without the app. This writes the file to import:

```bash
studytrace studyloop-export --study STUDY-ID --out sessions.json
```

## Next steps

- [Review sessions](sessions.md)
- [Compare measurements and export](data.md)
