# Add a study design

The [Templates](../platform/templates.md) page lists what stands in one file,
`templates/designs.yaml`. A design in it needs no code. It says only what is its own:

```yaml
- id: two-versions
  title: Two versions
  line: Which of two designs, tools or pages people get on better with.
  use: The same person can use both, with a different task for each.
  watch: >-
    What people learn with the first version helps them with the second. Half of them
    start with the other one, which spreads that equally but doesn’t remove it.
  papers:
    - {name: Charness 2012, url: "https://doi.org/10.1016/j.jebo.2011.08.009"}
  plan:
    question: Are people faster with version A or with version B?
    conditions: [Version A, Version B]
    participantDescription: People who would really use it
    tasks:
      - {title: Task A, description: Write what people do with the first version., minutes: 10}
      - {title: Task B, description: Write another task that is just as hard., minutes: 10}
    measureIds: [E14, S9]
```

`line` is all the list shows, so it says what the study would find out. `use` says when the
design fits and `watch` names its main risk, each in one or two sentences. `papers` are the
ones that say so; cite only what you have read.

## The plan

| Field | Meaning | Left out |
| --- | --- | --- |
| `question` | The research question | |
| `conditions` | What is compared, 1 to 12 names | |
| `factors` | Instead of `conditions`: two things you vary, with the two levels of each, such as `[[Layout A, Layout B], [Short page, Long page]]`. Everyone does the four combinations | |
| `secondFactor` | `between-subjects`: each person has one level of the second factor and does both of the first | Everyone does all four |
| `mainAnswer` | With `factors`: the answer the conclusion rests on. `interaction` (whether one factor depends on the other, or one group changes more), `first`, `second` or `all` | `interaction` with a `secondFactor`, else `all` |
| `participantDescription` | Who takes part | |
| `tasks` | What people do, each with `title`, `description` and `minutes`. Give one for each condition a person does | |
| `measureIds` | Measures of StudyLoop’s catalogue, the one that answers the question first | Give `statements`, `results` or `areas` |
| `statements` | Questions of your own, answered from 1 to 7 | |
| `perPicture` | `true`: the statements come after each picture | After each session |
| `questionnaires` | Questionnaires of the design’s own, as a study file has them under `instruments`. Name the scores that answer the question under `measureIds`, such as `cases-ai_wrong` for the score `ai_wrong` of the questionnaire `cases` | |
| `results` | What the researcher enters, each with `name` and `highest` | |
| `areas` | Parts of a picture or page that the eye tracker measures, drawn in StudyGaze. With a question mark, whether people looked at it | |
| `mainMeasure` | The measure that answers the question, by its name in the protocol, such as `Share of gaze on Main message` | The first measure |
| `design` | `between-subjects`: each person does one condition | Everyone does every condition |
| `groups` | `true`: the groups exist already, such as novices and experts. With two factors, the groups are the second one | Chance decides |
| `counterbalanced` | `false`: everyone does the conditions in the order given. With separate groups or one condition, `true` rotates the order of the tasks | Conditions rotate; tasks alone keep their order |
| `controlConditions` | The conditions without AI | |
| `recorders` | What StudyGaze records: `screen`, `gaze`, `browser`, `intellij`, `agents` | What the measures need |

The number of people, the length of a visit and the analysis follow from the plan, by the same
rules as in a [design conversation](../platform/how-the-assistant-plans.md). So a design can’t
promise an analysis that StudyLoop doesn’t do. The catalogue of measures is in
`protocol/src/protocol/schema/measure-catalog.json`.

Two kinds of text are only examples:

- A task or a text in a questionnaire that starts with “Write” says what the researcher has to
  write. A protocol can’t be applied while it stands there.
- A name that ends in a letter, such as “Version A”. The assistant asks what it is.

## Check it

```bash
uv run python -m middleware templates
```

lists every design with the number of people it needs, or names the one that makes no valid
protocol. `middleware/tests/test_designs.py` also applies each design, plans it and runs its
analysis on made-up data.

To find designs that the literature uses and StudyLoop lacks, see
[Finding designs in the literature](https://github.com/idreesshaikh/StudyLoop/blob/main/middleware/docs/templates.md).
