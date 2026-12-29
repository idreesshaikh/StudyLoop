# Studies of people and AI

What changes when people work with an AI: whether they do it better, whether they notice its
mistakes, whether they still learn. StudyLoop plans such studies in any field, records the AI
people used, and compares the conditions like in any other study.

## Start from a template

| You want to know | Template | The conclusion rests on |
| --- | --- | --- |
| Whether an AI makes the work better or faster | With and without an AI | The quality of the work, rated by somebody who doesn’t know how it was made |
| Whether people notice when it is wrong | When the AI is wrong | Right answers where its advice was wrong |
| Which assistant or model helps more | Two versions of an AI | The quality of the work |
| Whether people still learn | Practising with an AI | A test without the AI |
| What people use it for | How people use an AI | Their prompts, [sorted by kind](#sort-what-people-asked) |

For programming in VS Code there are two more, at the end of the list.

## What you can measure

| Measure | What it says | What it needs |
| --- | --- | --- |
| Prompts to the AI | How many each participant sent | ChatGPT, Claude or [your own prototype](#a-prototype-of-your-own) in Chrome with StudyBrowser, or Claude Code or Codex |
| Time with the AI | How long the chat was in front | [Chrome with StudyBrowser](record-with-studygaze.md#1-take-the-study-to-studygaze) |
| Trust in the AI | Three statements, the S-TIAS ([McGrath et al., 2025](https://doi.org/10.3389/frai.2025.1582880)) | Nothing |
| Right answers, apart for right and wrong advice | Whether people follow the AI only where it is right | [Your cases](#write-the-cases) |
| Quality, errors or a score | What people achieved | You enter it, under **Results you enter** |

Another assistant, such as Gemini, is in the screen video, but nothing counts its prompts. Count them
there and enter the number as a result.

## Decide before the first participant

**Which AI.** An assistant changes under the same name, so write down the model and its version and
record all participants within a short time. Use accounts of the study, with the memory switched off,
and start every session with a new chat.

**What people may do with it.** Say whether they have to use it, and whether they may hand in what it
wrote. In a study of writing, [15 of 77 students](https://arxiv.org/abs/2501.10551) handed in an essay
that ChatGPT had written alone. Compare people by the condition they were given, not by what they did
in it, or the two groups are no longer alike.

**Whether the condition without AI stays without.** In
[another study](https://economics.mit.edu/sites/default/files/inline-files/Noy_Zhang_1_0.pdf), 10 to 20%
of the people without ChatGPT used it anyway. Under **AI rules**, tick **Participants work without AI**
for that condition: StudyGaze and **Run** then point out each session there with a prompt. AI on a phone
is on no recording, so somebody has to be in the room.

**Doing or learning.** Work done with an AI says little about what people can do alone. If that is your
question, test them afterwards without it. In [a school trial](https://doi.org/10.1073/pnas.2422633122),
practice went better with ChatGPT and the exam went worse.

**Who rates the quality.** Two or three people who know the field and not the condition. Enter their mean
and report how well they agreed.

**What people say or what they do.** The trust questionnaire was tested against what people intend, not
against what they do. Ask it beside a result, not instead of one.

## Write the cases

To see whether people notice when the AI is wrong, choose the cases and its advice yourself, right in
some and wrong in others. Somebody who always follows the AI is right as often as the AI is, so one number
for all cases can’t tell them from somebody who thinks. The template **When the AI is wrong** counts the
two apart. As in [Schemmer et al. (2023)](https://arxiv.org/abs/2302.02187), people decide alone, see the
advice, and decide again.

![A case as participants see it: a hotel review, their first answer, what the AI says about it, and the question again](../assets/screens/case.webp)

Under **Edit details → Questionnaires**, choose **Edit…** beside **Cases**.

1. Write the case and the question people decide, and choose the right answer.
2. Below the line, write what the AI says. The text after it stands in one condition only, such as the
   AI’s explanation.
3. Choose **Duplicate page** until you have enough cases, or
   [make them from a spreadsheet](questionnaires.md#cases-and-stories).
4. **Try it** in each condition.

Write many: with two wrong ones, nobody can score more than 2, and people hardly differ. Schemmer et al.
used 16. Each participant gets them in another order, because the first ones shape how much people rely on
an AI ([Nourani et al., 2021](https://doi.org/10.1145/3397481.3450639)).

## Record it

1. In StudyGaze, open **Setup → Recorded → Browser** and name the website of the AI, such as
   `chatgpt.com`. Nothing is recorded on other websites. For Claude Code or Codex, choose the folder
   people work in under **New Session**.
2. Try one session yourself, as a pilot. Its AI has to appear beside the video, with the number of prompts
   you sent.

People tell an AI private things. Say in your consent form that the chats are recorded and also go to the AI’s
provider, that its answers can be wrong, and that nobody should write names or anything private
([Simple Chat](https://arxiv.org/abs/2511.19123) has a wording to start from). Give people a task that needs nothing
private, and read the conversations before you share them.

## A prototype of your own

If you built the AI that people use, StudyBrowser reads its chat too. A chat made with Streamlit’s
`st.chat_message` or with Gradio works as it is. On any other page, add one attribute to the element that
holds the words of a message:

```html
<div data-chat-role="user">Which one is cheaper?</div>
<div data-chat-role="assistant">The second one.</div>
```

Name the prototype’s address in StudyGaze, such as `localhost:8501`, and record a pilot. A chat isn’t read
if the page loads anew for every answer.

## Sort what people asked

What people ask often says more than how much they ask. In
[a programming course](https://doi.org/10.1145/3772318.3793207), asking for code with a detailed description
went with better grades, and pasting the bare error message with worse ones.

1. Name a result for each kind, such as *Asks for an explanation*, under **Results you enter**.
2. In StudyGaze, choose **Export AI Prompts…** in the study’s menu. The table has a row for each prompt.
3. Add a column with the name of each result and write 1 beside the prompts of that kind. Hide the
   condition while you do, and have somebody else sort some of them too: report how often you agreed.
4. Choose **Import Results…**. StudyGaze adds the prompts up by session, and each kind is compared like any
   other measure.

## What StudyLoop doesn’t do

It has no AI of its own for participants. And it can’t prove that nobody used an AI: it shows what its
recorders saw.

## Next steps

- [Start from a template](templates.md)
- [Write your own questionnaires](questionnaires.md)
- [Record with StudyGaze](record-with-studygaze.md)
