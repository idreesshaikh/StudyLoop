# Non-compliance sensitivity

Some control participants may use AI anyway, and some AI-condition participants
may not. **Non-compliance sensitivity**, at the foot of the **Plan** page of a
between-subjects study, simulates how far that moves each analysis from the true
effect of using AI, and how many participants each analysis then needs. The rates are
assumptions you set. The simulation reads nothing from your study data, and StudyLoop
cannot verify that a control condition stayed free of AI.

## Run a simulation

Fill in the fields and choose **Run simulation**.

| Field | What it sets |
| --- | --- |
| **Effect of using AI** | The change AI causes in the measure, in standard-deviation units |
| **Participants per condition** | 4 to 1000. Starts at half your planned number |
| **Controls who use AI** | The share of the control condition who use AI anyway |
| **AI-condition non-users** | The share of the AI condition who do not use it |
| **Who they are** | **Anyone, at random**, or **By skill**: the weakest controls use AI and the strongest in the AI condition skip it |
| **Sensitivity** and **Specificity** | The share of real AI users the checks mark, and the share of non-users they correctly leave unmarked |

How well StudyCode's own checks catch AI use has not been measured. The two rates start
empty, and the ones you enter are your assumptions.

## Read the table

**Simulated estimates by analysis** compares three ways of analysing the same
simulated studies:

| Analysis | What it compares |
| --- | --- |
| **As assigned** | The conditions as assigned |
| **Without marked controls** | The conditions after leaving out controls a check marked as using AI |
| **By check result** | Everyone a check marked as using AI against everyone else |

For each one the table gives the bias (the average estimate minus the true
effect), the coverage of the 95% interval, how often the test rejects "no
difference", and the number of participants per condition needed to reject it in 80% of
simulated studies. The last analysis has no required sample size. The same inputs
always give the same table.

Rejecting "no difference" is not power to recover the true effect when an analysis
is biased. Use the table to choose an analysis and a recruitment margin, and plan
a contamination sensitivity analysis alongside it.

## Next steps

- [Create participant links](participants.md)
- [Sessions without AI](control-arm-review.md) for what the captured data shows
