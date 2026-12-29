# Example walkthrough

A script for showing StudyLoop to others in ten minutes. After
[installing it](../get-started/index.md), run:

```bash
studyloop example
```

The example lives in a temporary folder and is deleted when you stop it with
++ctrl+c++. Files you download stay in your download folder. To show the design
conversation too, [connect a model](../reference/model-providers.md) before.

## Explore the workflow

1. Open **Example: Copilot and bug fixing (synthetic data)**. Inspect its
   applied protocol and saved recruitment plan.
2. In **Run**, inspect who works under which condition and what each link captures.
   The 26 example links are illustrative and cannot connect an editor. Choose **3 need a
   look** to go through the gaps in a recording and the AI-use signal in a session without AI.
3. In **Data**, compare the 25 simulated sessions by condition.
   Beside **Time to first passing test**, show which sessions aren't complete, then choose
   **P13** to open the one whose tests never passed.
4. Choose **Export**, then **Data (.zip)**. The example bundle contains the
   protocol, design card and data dictionary, with zero observation rows.
5. Create a separate study and enter the protocol details directly. Review and
   apply the draft, then inspect its plan.

Example inputs for manual entry:

- Question: Does Copilot change time to the first passing test on Java bug fixes?
- Design: within subjects; conditions `without AI` and `with Copilot`.
- Participants: professional Java developers; 24 planned participants.
- Tasks: add two entries, one for each matched bug in the same Java service.
  Each developer fixes one bug per condition using the supplied test suite.
- Session: 45 minutes, with counterbalanced condition order.
- Measures: **Time to first passing test** and **Workload (raw NASA-TLX)**.

The count and duration are illustrative assumptions, not a justified sample
or observed Copilot effect. A paired comparison does not model every period
or carryover effect; see [planning limits](planner.md).

For live editor capture, create a separate study and follow the
[StudyCode setup](../extension/index.md). The seeded links cannot be used for it.
The [user guide](../get-started/example-study.md) explains each
tab of the example for readers who are not presenting it.
