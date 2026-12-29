# Review and apply the protocol

Whatever route you used to fill the protocol draft, it becomes the study's
protocol only when you review it and apply it. This page covers
that review, what applying changes, and what to do when the protocol changes
later.

## Review the draft

Choose **Review protocol** on the draft. The dialog shows what will be applied, in plain
words, with its sections listed on the left as in **Protocol details**:

- anything you must fill in first, each with **Fix**, and why the draft cannot be
  applied yet, if it cannot;
- **What changes** since the version you last applied, when there is one;
- **Threats to validity**: what the design can't balance out, such as a task everyone
  repeats or a task that always comes first. You can still apply the protocol. Change the
  design, or keep the threat in mind for your paper;
- the study, design and conditions, participants, tasks, measures and AI rules (when set);
- **Other settings**: what StudyLoop or a template set for you.

![Review protocol dialog showing a compiled protocol and the Apply protocol button](../assets/screens/review-draft.webp)

## Apply it

Choose **Edit details** to change something, or **Apply protocol** to make this
version the study's protocol. StudyLoop records who applied it, and the dialog then
offers **Plan recruitment**. **Apply protocol** stays off while something is
missing or invalid.

Until you apply one, **Plan** and **Run** are not available, and **Data** stays
empty. That includes a study that started from a [template](templates.md): the
template is only its starting draft, so review it here before you plan or recruit.

The applied protocol sets:

- the conditions and the order each participant meets them in;
- the measures and the instruments that capture them;
- the consent statement StudyCode shows when a participant connects;
- StudyCode's capture settings;
- the analysis plan and the checks it must pass.

## How compiling works

- **No model is involved.** The same plan always becomes the same protocol, a YAML file
  with a version.
- **It is checked.** Missing conditions, measures or participant counts are named
  as errors and never filled in with defaults.
- **Errors stop it.** While the protocol has one, **Apply protocol** stays off.

## Changing the protocol later

You can come back at any time, change the draft and apply it again. Until you
do, the study reads **Changes not applied** and keeps running with the version you
applied. A new
version is for the participants you add afterwards. Everyone else keeps the
protocol they were added with, so their sessions record what they consented to,
and StudyCode does not ask for consent again. To change what an issued
link captures, revoke it and give the participant a new link. Links created before
StudyLoop stored this have no saved protocol and follow the current one.

## Consent and responsibility

StudyLoop does not grant ethics approval. It makes the capture decision explicit:
the participant sees a consent statement written from the protocol, and StudyCode
applies the protocol's capture settings. You remain responsible for review by
your institution and for deciding when a change needs a new review.

## Next steps

- [Collect the literature](library.md) behind your decisions
- [Plan recruitment](planning.md)
