# Report against the empirical standards

Software engineering venues review experiments with people against the ACM
SIGSOFT [Empirical Standards](https://github.com/acmsigsoft/EmpiricalStandards):
the [General Standard](https://github.com/acmsigsoft/EmpiricalStandards/blob/master/docs/standards/GeneralStandard.md)
and the standard for
[Experiments (with human participants)](https://github.com/acmsigsoft/EmpiricalStandards/blob/master/docs/standards/Experiments.md).
This page goes through the essential items of the experiments standard, in its
order, and says which StudyLoop records or computes and which only you can
write. The items are paraphrased; read the standard itself before you submit.

StudyLoop records the design and computes the planned analysis. It does not
judge whether the study is valid, and nothing it exports says so.

## Method

| The standard asks you to | What StudyLoop gives you | What stays yours |
| --- | --- | --- |
| State formal hypotheses, two-sided unless a one-sided one is justified | The research questions, and the [preregistration draft](../platform/data.md#preregister-your-study), which marks hypotheses as missing | Writing each hypothesis. The planned tests are two-sided |
| Describe the dependent variables and how they are measured | The main measure, named before the data came in. Each measure's name, what records it and its field in the data, in the design card; survey wording, scales, scoring, source and licence | Units, and why each measure fits its construct |
| Describe the independent variables and how they are manipulated | Conditions and the AI access each allows, in the design card | |
| Describe extraneous variables and how they are controlled | A pre-task covariate, when the protocol names one (adjusted for when means are compared); the order of conditions, balanced or fixed; period and order effects in the [planner](../platform/planning.md) | Every other extraneous variable you know of |
| Justify the sample size | The saved recruitment plan: the power analysis, its assumptions and the power at the planned number | Where the assumed effect and spread come from |
| Relate the phenomenon's characteristics to the constructs | | All of it |
| Describe the design and protocol: treatments, materials, tasks, allocation, periods, logistics | The design card: conditions, tasks with their version and content hash, allocation, session length, surveys and when they run | Logistics outside StudyLoop, and the task materials themselves, which the replication kit does not hold |
| Explain random assignment, or justify its absence | How participants were allocated to conditions and orders, and how many links and sessions each condition had | Why, if you did not randomise |
| Describe the experimental objects and justify their choice | Each task's description, materials, version and content hash | Why you chose those tasks, and any confound between task and condition |
| Use a design that fits the questions | Each measure's analysis is chosen for the design (paired or separate groups) | Whether the design fits your questions |
| State whether there were incentives, and which | | All of it. The protocol does not record incentives |

## Results

| The standard asks you to | What StudyLoop gives you | What stays yours |
| --- | --- | --- |
| Describe the participants | The participant description and planned number; who took part in each condition, excluded and pilot sessions, and your decisions on sessions | Demographics you collected yourself |
| Report descriptive and inferential statistics that fit the data, and justify the tests | Per-condition descriptives, one value per person, and the planned test with the reason for it, in the [analysis report](../platform/data.md) | Any analysis beyond the planned one |
| Report effect sizes with confidence intervals | An effect size with its 95% interval beside every test | |

## Discussion

| The standard asks you to | What StudyLoop gives you | What stays yours |
| --- | --- | --- |
| Discuss construct, conclusion, internal and external validity | The facts a discussion needs: deviations from the protocol, protocol versions sessions ran under, missing data, and the limits of each AI-use signal ([scope and limits](scope.md)) | The discussion itself |
| Discuss alternative interpretations | | All of it |

## What else helps

The standard also lists desirable items. StudyLoop supports several:

- **Supplementary material.** The replication kit holds the protocol, each
  version sessions ran under, the de-identified data, the analysis report and
  pinned software versions. Add the task materials yourself.
- **AI use and models.** The design card and report say in how many sessions of each
  condition AI use was recorded, and which models were named. People who were allowed AI
  and didn't use it make a difference between conditions look smaller. Papers that study
  AI tools are asked to [report the model and its
  version](https://arxiv.org/abs/2508.15503), and it can differ from the one the protocol
  planned.
- **Preregistration.** Register the draft before the first participant session.
- **Deviations.** If the protocol changed after the first session that isn't a
  pilot, the design card and report say so, with the sessions each version had.
- **Distributions.** The analysis report draws the data for each measure.
- **Design name.** The design card names the design: within-subjects or
  between-subjects, with the order of conditions.

StudyCode's AI-use signals are observations whose error rates are still being
measured. Report them as what participants' editors recorded, never as proof
of AI use or of its absence.
