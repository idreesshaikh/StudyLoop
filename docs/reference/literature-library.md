# The literature library

StudyLoop keeps a library of published studies in which people took part. The
[design conversation](../platform/design-conversation.md) finds similar studies in it, and you can
search it yourself on a study's [Literature](../platform/library.md) page.

You don't have to do anything for it. It fills itself in the background the first time you
start StudyLoop, and asks for new papers once a day after that. **Settings** shows how
many papers it has and when it was last updated.

## What is in it

Papers from 58 venues in human-computer interaction, eye tracking, software engineering,
learning, visualization, accessibility, human factors, recommender systems, reading and
psychology, since 2000, and preprints from arXiv since 2022. In December 2026 that was
about 33,000 papers.

A paper is in the library if its abstract says that people took part, by simple rules: a
number of participants, "user study", "within-subjects", "eye tracking" and the like.
Nobody has checked the papers one by one. So the library is good for finding studies like
yours. It is not a systematic review, and a paper's absence means nothing.

The number of participants and the design shown with a paper are read from its abstract by
the same kind of rules. In a check of 60 papers in December 2026, 52 numbers were the
study's, six counted only one of its groups or parts, and two were something else. So check
them in the paper before you cite them.

## How similar studies are found

1. The library is searched for the words of your goal. Papers that share more of them
   come first; newer and more cited papers get a small advantage.
2. If fewer than three papers have most of the words, StudyLoop also asks Semantic Scholar
   for the topic and adds what it finds, in time for your next message.

A search of your own waits up to eight seconds for that. Only search words are sent, never your
messages.

## A key makes it more reliable

The papers come from [Semantic Scholar](https://www.semanticscholar.org/product/api), which
can be used without a key. Without one you share its limits with everybody, so filling the
library can take several attempts. A key is free: ask for it at
[Semantic Scholar](https://www.semanticscholar.org/product/api#api-key-form) and paste it
under **Literature** in **Settings**.

## On a server

`MIDDLEWARE_S2_API_KEY` sets the key and `MIDDLEWARE_LITERATURE=0` turns off every request
to Semantic Scholar; the library then stays as it is. To bring it up to date by hand, for
example before a workshop without internet:

```bash
uv run --no-sync --env-file .env.local python -m middleware literature
```

The venues are listed in `middleware/src/middleware/literature_sources.json`. Add one by
the name Semantic Scholar gives it, and the next update reads it from its start date.

## Licence

The papers' details come through Semantic Scholar's API under
[its licence](https://www.semanticscholar.org/product/api/license). It asks you to name
Semantic Scholar where you show the data, and to cite
[*The Semantic Scholar Open Data Platform*](https://arxiv.org/abs/2301.10140) in a
publication that uses it. Abstracts can have licences of their own, so
StudyLoop comes without any and leaves them out of exports and replication kits.

## Next steps

- [Literature](../platform/library.md), the page with your study's own papers
- [How the assistant plans](../platform/how-the-assistant-plans.md)
