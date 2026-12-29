# How the assistant plans

The [design conversation](design-conversation.md) follows rules that a methodologist
would. This page lists them all, with the reason and the literature behind each, so that
you can disagree with one and defend the plan you end up with.

The rules are part of StudyLoop, not of the language model. The model understands your
messages and words the replies. What is asked next, every number and every warning are
computed, so they are the same with any model and on any day.

## What it asks

Six questions at most, in this order, and only those your messages haven't answered yet.
Each is asked once. If you don't know an answer, the assistant suggests one with its
reason, and you go on.

| Question | Why now |
| --- | --- |
| What do you want to find out? | Published guides for planning a study differ in much, but they all start with the purpose ([Coleman and Montgomery 1993](https://doi.org/10.2307/1269280), [Kitchenham 2002](https://doi.org/10.1109/TSE.2002.1027796)) |
| What is compared? | It decides which designs are possible |
| Could the same person do both? | It decides between them, and with that how many people you need |
| Who can take part, how many, for how long? | Of ten researchers interviewed about designing experiments, eight named time as a limit ([Eiselmayer 2019](https://doi.org/10.1145/3290605.3300447)) |
| Which result would convince you? | It names the one measure that answers the question |
| What will people do? | Tasks can only be planned once it is clear what they have to show |

Say "draft it" at any point and it fills in the rest.

## What it fills in

You can change each of these in a sentence. The plan marks what the assistant chose.

| When you leave open | It chooses | Because |
| --- | --- | --- |
| Who does what | Each person does every condition, unless having done one gives the other away. Getting quicker with practice is no reason for separate groups | Everyone is compared with themselves, so differences between people don't get in the way ([Charness 2012](https://doi.org/10.1016/j.jebo.2011.08.009), [MacKenzie](https://www.yorku.ca/mack/RN-Counterbalancing.html)) |
| The order | Balanced: every order is done by equally many people | Practice and tiredness then fall on all conditions alike ([MacKenzie](https://www.yorku.ca/mack/RN-Counterbalancing.html)) |
| How many people | As many as notice a medium difference (d = 0.5) four times in five, rounded up to share the orders or groups equally: 34 if everyone does two conditions, 128 in two groups; 48 and 258 with three conditions, because each pair is a comparison of its own; 48 with two factors, which give three answers; 128 if the question is whether one group changes more than the other | The usual convention, and the numbers for two agree with [Brysbaert 2019](https://doi.org/10.5334/joc.72) |
| How many people, with nothing to compare | Eight, as a first round | Small rounds find the most common problems. No fixed number finds them all, so fix them and repeat ([Schmettow 2012](https://doi.org/10.1145/2133806.2133824)) |
| How many people, when your measures are related to each other | As many as find a medium relation (rho = 0.3) four times in five: 90 for one relation, more for several | The usual convention again. Each relation tested is a chance of a false finding, so the p-values are corrected and it takes more people |
| The tasks | Yours stay as you said them. If they are too few, more of the same kind with other material, so that everyone has one for each condition | Whoever repeats a task already knows it ([Feitelson 2021](https://arxiv.org/abs/2103.08769)) |
| Several short tasks, of ten minutes or less | One set of all of them for each condition, with other material in each set | Every condition then has every kind of task, and still nobody does one twice |
| The main measure | The result your question names, or else the first measure | Of several measures one can differ by chance, so the conclusion rests on one that was named beforehand ([CONSORT 2025](https://doi.org/10.1136/bmj-2024-081124)) |
| The main question, with two factors | Whether one group changes more, if the second factor is groups of people. Otherwise the three answers count alike, until you choose one | Whoever compares two groups that both do everything asks how differently they change. One question named beforehand needs no correction for the others |
| The length | The tasks, the questionnaires and ten minutes to welcome people, with five more to calibrate an eye tracker | Our own estimate. Try it in a pilot |

It suggests measures only from [what the tools can record](../reference/scope.md) or a
questionnaire can ask, and measures of program code only if people work with code.

## What it warns about

Only what applies to your plan. The assistant names the most serious one first and at most
one in a reply, and never tells you the same one twice.

| Your plan | The warning | Based on |
| --- | --- | --- |
| Measures a reaction time | A recording isn't exact enough. An experiment program such as PsychoPy has to run beside it, and you enter its average | The time of a picture in the screen video is exact to about 33 ms |
| Compares nothing | It shows where people get stuck, not whether something is better | [Dasgupta 2014](https://pmc.ncbi.nlm.nih.gov/articles/PMC4041504/) |
| Compares groups that exist already, such as novices and experts | Whatever else they differ in could explain the difference, so it is no proof of a cause | [Dasgupta 2014](https://pmc.ncbi.nlm.nih.gov/articles/PMC4041504/) |
| Compares such groups, and you want the same people in both | Nobody can be an expert and a novice. It says so once; if you insist, it does as you say | |
| Has everybody in the same order, such as before and after a training | A better second result can be practice | [Feitelson 2021](https://arxiv.org/abs/2103.08769) |
| Has fewer people than a medium difference needs | Says how large a difference has to be to show, and how many people a medium one needs. When everyone does every condition, more tasks in each help too. Once you have worked out your own number under [Plan](planning.md), that one counts | [Brysbaert 2019](https://doi.org/10.5334/joc.72), [Brysbaert and Stevens 2018](https://doi.org/10.5334/joc.10) |
| Can't share its people equally among the orders | Names the next number that can | [MacKenzie](https://www.yorku.ca/mack/RN-Counterbalancing.html) |
| Varies two factors at once | Whether one difference depends on the other is the hardest to show. With the same people, that change has to be about twice as large as the difference itself | A difference between two differences varies twice as much |
| Has two groups in the same order, such as before and after with a training for one of them | Only how differently the two groups change shows what the training does, so that is the main question. The second test alone can be better through practice | [Marsden and Torgerson 2012](https://doi.org/10.1080/03054985.2012.731208) |
| Has more than three measures | One can differ by chance, so the conclusion rests on the main one. Testing four reading measures gave a false alarm in 15% of simulated studies instead of 5% | [von der Malsburg and Angele 2017](https://arxiv.org/abs/1504.06896) |
| Has tasks that take longer than the visit | Shorten them, or plan a longer visit | The minutes of the tasks, added up for one person |
| Is longer than 90 minutes, or 60 with an eye tracker | Plan a break, and calibrate again | [Sharafi 2020](https://doi.org/10.1007/s10664-020-09829-4) |
| Uses an eye tracker | Trackers can be off by a degree or more, so compared things have to be large and apart | [Fundamentals of eye tracking, part 6](https://doi.org/10.3758/s13428-025-02937-3) |

It doesn't copy what others usually do. The most common number of participants in the papers of CHI 2014 was
twelve ([Caine 2016](https://doi.org/10.1145/2858036.2858498)), which shows only large
differences reliably even when everyone does both conditions.

## The papers beside the plan

**Similar studies** are found in StudyLoop's
[library of published studies](../reference/literature-library.md) by the words of your
goal, and by a search on Semantic Scholar if the library has little on it. The model sees
their summaries when it answers and is told to name no other paper. A numbered reference
that isn't among them is removed. If a reply names a paper that you can't find beside the
plan, don't trust it. The papers show what others did. The rules above don't depend on
them.

## What the model still gets wrong

It can misunderstand you, and it words suggestions such as the tasks. So read the plan:
everything it understood is there, and saying what is wrong corrects it.

We test the conversation in three ways, all with made-up people:

- **Does it note what is said?** `scripts/check_understanding.py` sends made-up messages and
  compares what the model notes with what a careful person would.
- **Does a conversation end with the right study?** `scripts/rehearse_chat.py` lets 16
  simulated researchers talk to it, among them a novice, somebody who changes their mind
  and somebody whose study doesn't fit StudyLoop, and checks the plan they end up with.
- **Does it plan what researchers did?** The same script plays the authors of ten published
  studies of people and AI, who know their question and their people but not the design. In
  the last run of each, seven plans matched the paper and one study was rightly refused,
  because it needs hundreds of people online. One plan had the same people in both
  conditions where the authors had two groups, and one asked people how well they had
  understood the code where the authors tested it.

This keeps us from breaking the conversation. It says nothing about how real researchers
get on with it, because simulated ones are easier to please.

## What it can't do

It plans studies in which one person at a time works at a computer. For interviews, online
surveys, groups working together or everyday life over days it says so and names a better
tool. If it takes your study for one of these by mistake, describe how a session goes,
and it plans on. It doesn't replace an ethics review, a statistician for an unusual design, or a
pilot.
