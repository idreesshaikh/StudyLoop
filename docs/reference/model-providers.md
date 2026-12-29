# Connect a model

The [design conversation](../platform/design-conversation.md) needs a language model. You
choose which one, and it runs under your own key. Everything else in StudyLoop works
without one.

## Connect it

1. Open **Settings**, at the top right, or choose **Connect a model** in a new study.
2. Choose a **Provider**. For one on the internet, choose **Get a key**, create a key
   there and paste it into **Key**.
3. Choose a **Model** from the provider's list.
4. Choose **Connect**. StudyLoop sends a short test message first. A model that can't
   answer it in the form a plan needs, or that misreads it, is refused with the reason.

![Settings with a provider, a key and a model for the assistant](../assets/screens/settings.webp)

You can change the model at any time, also in the middle of a conversation.

## Which one to choose

| Provider | Good to know |
| --- | --- |
| **Mistral** | The provider we have tested most conversations with |
| **Google Gemini** | A free key is enough: in December 2026 it allowed 15 requests a minute and 500 a day for each model. We tested full conversations with `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite` |
| **OpenAI** | Works through the same interface. We haven't tested full conversations with it |
| **Ollama**, **LM Studio** | Run on your own computer, so nothing leaves it. Start the program and load a model first. Not tested with full conversations; small models misread more, see below |
| **Another provider** | Any address that works like OpenAI's chat completions, usually ending in `/v1` |

Each message takes two or three requests: one to read it, one to answer, and sometimes a
second reading. What that costs depends on the model; providers list their prices.

How well a model reads you matters more than how well it writes. In December 2026 we
sent each made-up messages and compared what it noted with what a careful person would:

| Model | Noted right |
| --- | --- |
| `mistral-medium-3-5`, `mistral-medium-latest` | 24 of 24 |
| `gemini-3.5-flash-lite` | 27 of 28 |
| `gemini-3.1-flash-lite` | 31 of 36 |
| `mistral-5-nano` | 21 to 23 of 24 in three runs |
| `ministral-14b-latest` | 21 of 24 in two runs |
| `ministral-8b-latest` | 20 and 22 of 24 |
| `ministral-3b-latest` | 17 of 24 |
| `mistral-small-latest` | 14 of 24 |

We improved the instructions with the same messages, so expect somewhat less with yours.
[How the assistant plans](../platform/how-the-assistant-plans.md) says what else is tested.

## What the provider receives

The text of the design conversation, the plan so far and the summaries of the published
studies shown beside it. Never recordings, sessions or participants' data. Don't write
names or other details about participants into the conversation, and check your
provider's terms on what happens to the text. With a free Gemini key, for example, Google
may read it and use it to improve its products, except in the EEA, Switzerland and the
United Kingdom ([Google's terms](https://ai.google.dev/gemini-api/terms)).

The key is kept on your computer, in `~/.config/studyloop/settings.json`, readable only by
your user account. It is sent to its own provider and to nobody else, and StudyLoop never
shows it again.

## When it does not work

StudyLoop says what the provider answered. The usual causes:

| Message | What to do |
| --- | --- |
| The provider doesn't accept this key | Copy the key again, all of it, and check that your account may use the API |
| The model misread a simple test message | Choose a larger model |
| The provider has had too many requests | Free plans allow only a few a minute. Wait a moment and send the message again |
| The provider answers no more requests today | The daily limit of a free plan is used up. Go on tomorrow, or choose another model |
| Nothing answers at this address | Start Ollama or LM Studio, and check that its server is turned on |

If a model stops working in the middle of a conversation, your message stays. Choose
**Try again**, or connect another model and go on. You can always
[enter the protocol yourself](../platform/manual-entry.md).

## On a server

On a server for several people, whoever runs it sets the model for everybody, with
environment variables. The Settings page then only shows which one it is.

| Variable | Use |
| --- | --- |
| `LLM_API_KEY` | The key. By itself it connects Mistral |
| `LLM_BASE_URL` | Another provider's address, such as `http://127.0.0.1:11434/v1` for Ollama |
| `LLM_MODEL` | The model |
| `LLM_DESIGN_MODEL` | A model for the design conversation, if it should be another one |
| `LLM_TIMEOUT_S`, `LLM_STREAM_TIMEOUT_S` | Seconds to wait for an answer (60) and for one that arrives in parts (120) |
| `LLM_MAX_RETRIES` | How often a failed request is repeated (2) |
| `LLM_ALLOW_HTTP` | `1` allows an unencrypted connection to another computer |

## Next steps

- [Design conversation](../platform/design-conversation.md)
- [Run StudyLoop on a server](configuration.md)
