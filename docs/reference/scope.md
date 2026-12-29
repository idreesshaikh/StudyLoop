# Scope and limits

StudyLoop supports studies in which each participant works alone on a task at a
computer, with or without AI. It connects study design, participant capture and
analysis hand-off through one explicit protocol. This page says what that covers, what
it does not, and what its numbers and signals cannot show.

## What it supports

- Configuring questions, tasks, conditions, participants, measures and an analysis
  plan from templates, a conversation or a form.
- Asking [questionnaires](../platform/questionnaires.md) of your own, in several languages.
- Compiling the decisions you review into a validated protocol.
- Deriving assignment, consent and what is recorded, for StudyGaze or for StudyCode in
  VS Code.
- Collecting study-scoped events, with optional code or provider measurements.
- Running tagged pilot sessions to check capture and recipe compatibility.
- Exporting datasets, dictionaries, notebooks, reports and replication kits.
- Exploring literature and inspecting planning calculations with their assumptions.

## What it does not do

StudyLoop does not grant ethics approval, recruit participants, enforce university
workflows or certify statistical validity. It is not a general research assistant, a
paper-writing service, or a tool for teams working together, fieldwork, clinical trials
or online surveys.

Its analysis describes one condition, relates the measures of one condition to the main one,
compares 2 to 12 conditions in pairs, or answers for two factors with two levels each, where the second can be groups of people: novices and experts
with two tools, or people with and without a training, before and after it. For anything else,
such as three points in time, a model of each trial, or a regression with several predictors,
[export the data](../platform/data.md#download-the-records) and use a model of your own.

## What its numbers and signals cannot show

- **AI use.** StudyCode's signals are heuristics whose error rates have not been
  measured. They cannot verify that a no-AI condition stayed free of AI, and a
  missing signal does not show that no AI was used. See
  [Sessions without AI](../platform/control-arm-review.md).
- **Sample sizes.** An estimate depends on the effect, spread and dropout you
  assume. See [Plan recruitment](../platform/planning.md).
- **Capture.** StudyCode records editor and tool events. It excludes source text,
  keystrokes and clipboard content. Other tools you enable, such as transcript or
  snapshot capture, have their own content policies to review first. See
  [Privacy](../extension/privacy.md).
- **Examples.** Synthetic sessions are marked, left out of research exports and
  estimates, and never a finding.

## More detail

The developer notes cover the design behind these limits:

- [Architecture](../develop/architecture.md)
  for how the web app, server, StudyCode and analysis fit together
- [Planner guide](../develop/planner.md)
  for methods, supported combinations and numerical checks

## Next steps

- [Design a study](../platform/index.md)
- [Install StudyLoop](../get-started/index.md)
