# Questionnaires

Ask participants anything, in their own language: write a questionnaire yourself, bring one
from LimeSurvey, or use a published one. StudyGaze asks it on the study’s computer, over the whole
screen, at the moment you choose.

![The questionnaire editor with a made-up questionnaire: the page participants see at the left, the chosen question's settings at the right](../assets/screens/questionnaire.webp)

## Make one

On **Protocol**, choose **Edit details** and go to **Questionnaires**. A study that you make in
StudyGaze has the same editor under **Setup → Questionnaires**.

- **New questionnaire…** starts an empty one.
- **From a file…** opens a LimeSurvey survey, or a questionnaire you saved in another study.
- A published one comes with its measure. Tick **Usability**, for example, and participants get
  the System Usability Scale.

At the left is the questionnaire as participants see it. Choose a part of it to change it at the
right. **Try it** asks you everything and shows the scores your answers give; nothing is saved.

## Kinds of questions

| Kind | What participants do | In the data |
| --- | --- | --- |
| **Rating** | Choose a point on a scale. You write its points, one per line, such as `1 = Not at all` and `7 = Completely` | The number |
| **Yes or no** | Choose one | 1 for yes, 0 for no |
| **One answer** | Choose one from your list, or write their own words under **Other** | The answer’s words |
| **Several answers** | Tick any. One of them can rule out the others, such as “None of these” | A column for each answer, 1 or 0 |
| **Number** | Type a number | The number |
| **Written answer** | Write a line, or several | Their words |
| **Text to read** | Read it: a story, a message, what an AI says | |
| **New page** | Go on to a new page | |

These settings work with most kinds:

- **Statements.** Type several, one per line, and they become a table answered in the same way.
- **Without an answer.** Participants are reminded once and can then go on. You can require an answer, but
  that makes people guess, so do it only where the study can’t go on without it. They can always skip the
  whole questionnaire, because taking part is voluntary.
- **Shown.** Ask a question, or a whole page, only after a certain answer to an earlier one.
- **Has a right answer.** The right answers are counted as a score. **Also counted as** counts some of them
  once more under a name, such as *When the AI is wrong*. An **attention check** has a right answer too, but
  no score counts it: the data say how many each person missed.
- **Random order.** Each participant gets the statements, or the answers to choose from, in another order.

## Cases and stories

A **Text to read** can stand in some conditions only. So two groups read different words and
answer the same questions. **Try it** shows each condition.

A page can close the one before it, under **The page before**:

- **Is closed**, when a later page gives an answer away.
- **Is closed and stays in view**, when people decide again about the same case. Their first
  answer stands above the new question and can’t be changed any more.

With several cases, make one and choose **Duplicate page**. With many, write them in a spreadsheet, a row
for each, and save it as CSV:

| review | advice | right answer | also counted as |
| --- | --- | --- | --- |
| Breakfast ends at nine, also on Sundays. | made up | Genuine | When the AI is wrong |
| A perfect stay in every way! | made up | Made up | When the AI is right |

1. Make one page, and write a column’s name in braces where its text belongs: `{review}`, or
   *The AI says: {advice}*.
2. Choose the page, then **Choose table…**. It becomes a page for each row. The columns **right answer**
   and **also counted as** are optional.

Tick **Random order** on each page that should change places. A page that closes the one before it moves
along with it, and all others stay where they are. The order each person got is in `sessions.csv`.

## Scores

Under **Scores**, type them as papers print them, one per line. The numbers are the blue ones
beside the statements, and an `R` reverses one:

```text
Curiosity: 1, 4, 7R
Trust: 2, 5R, 8
```

A score is the mean of its statements or their sum. It is missing when an answer is missing.
Participants never see it.

Each score can then be ticked under **Measures**, and so can each rating, number and yes or no
question that is in no score. For a shorter name in tables and charts, give a question a score of its own,
such as `Difficulty: 1`.

## When it is asked

**Asked** is once before the first session, before, during or after each session, once after the
last, or after each picture that StudyGaze shows, where people rate with a number key. **In the
conditions** and **With the tasks** limit it further.

**During each session**, it comes to the front after the minutes you set and goes away after the last
answer. With 0 it opens at once: the questions are then the task itself, such as cases people decide. Without
a number you open it yourself. The recording goes on, so the time for the answers is part of the session.

## Several languages

1. In the questionnaire’s settings, **Written in** is the language you wrote it in. Under
   **Also in**, add the others.
2. Choose a language at the top. Each text then has a box for its translation, and **Next
   one** takes you through what is left. A published translation can be pasted as a list.
3. In StudyGaze, **New Session** asks for the participant’s **Language**. A text without a
   translation is shown in the language you wrote it in, and the review of your protocol lists it.

StudyGaze translates its own buttons, such as **Continue**, into 21 languages. Answers are stored in the
same way in every language, and `sessions.csv` has a `language` column.

!!! note "A translation is a new instrument"
    For a published scale, look for its published translation first. If you translate it
    yourself, have somebody else translate it back and compare. Before you compare the scores of
    two language groups, check that the scale measures the same in both
    ([Putnick & Bornstein, 2016](https://doi.org/10.1016/j.dr.2016.06.004)).

## From LimeSurvey

In LimeSurvey, export the survey as **Survey structure (.lss)**. All languages come along, with the texts
between the questions, the conditions under which each is shown, and random orders. When StudyLoop opens the
file, it names what has no place here, such as rankings, uploads and dates. LimeSurvey doesn’t export which
answers are right or how scores are made, so set those yourself.

## Use it again

**Save file…** in the questionnaire’s settings writes it to a file with every language and score. Many
published scales may not be passed on or changed freely, so check the licence before you share one.

## Limits

- A study with **StudyCode in VS Code** asks its questionnaires there: ratings only, in one language, before
  or after each session.
- StudyGaze asks questions while you are in the room. For a survey sent to people at home, use a
  survey tool.
- Answers can identify somebody: a free text does, and so can age, job and place together.

## Next steps

- [Enter the details directly](manual-entry.md)
- [Record in several places](record-with-studygaze.md#record-in-several-places)
- [Compare measurements and export](data.md)
