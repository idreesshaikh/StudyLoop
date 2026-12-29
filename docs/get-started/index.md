# Install StudyLoop

StudyLoop runs on your own computer, under macOS, Windows or Linux, and opens in your
browser. It needs no account.

## Install and open it

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings its
   own Python.
2. Install StudyLoop:

    ```bash
    uv tool install https://github.com/idreesshaikh/StudyLoop/releases/download/v1.1.1/studyloop-1.1.1-py3-none-any.whl
    ```

3. Open it:

    ```bash
    studyloop
    ```

The first time takes up to a minute, because your computer checks a new program. Then your
browser opens with an empty list of studies. Leave the terminal open while you
work, and stop StudyLoop there with ++ctrl+c++.

To look around first, [try the demo](https://idreesshaikh.github.io/StudyLoop/demo/) on the website, or open an example study with simulated participants. It is deleted
when you stop it, and never mixes with your own studies:

```bash
studyloop example
```

## Connect a model

The [design conversation](../platform/design-conversation.md) needs a language model of
your choice: a provider you have a key for, or a program such as Ollama on your own
computer. Choose **Connect a model** in a new study, or open **Settings** at the top
right. [Connect a model](../reference/model-providers.md) explains the choice and what
the provider receives.

Everything else works without one: templates, the protocol form, planning, participant
links and the analysis.

## Which tool records your study

StudyLoop plans a study and compares what was recorded. The recording is done by the
tool that fits the work you study, and a study can use several.

| You want to record | Tool | Where it runs |
| --- | --- | --- |
| Eye movements and the screen, on a Mac beside you | **StudyGaze** | A Mac app ([install](https://github.com/idreesshaikh/StudyLoop/tree/main/studygaze#install), [your first session](https://github.com/idreesshaikh/StudyLoop/blob/main/studygaze/docs/first-session.md)) |
| The same, started from scripts | **StudyTrace** | The terminal of a Mac ([install](https://github.com/idreesshaikh/StudyLoop/tree/main/studytrace#install)) |
| Programming in VS Code, on each participant's own computer | **StudyCode** | An extension that [participants install](../extension/install.md) |

StudyGaze and StudyTrace work without StudyLoop, too. The other way round, StudyLoop
takes [recordings from any tool](../reference/recorders.md) that writes its file format,
and results you enter yourself.

## Your studies

They are kept in one folder, `StudyLoop` in your home folder. Copy it while StudyLoop is
closed and you have a backup. `studyloop --folder PATH` keeps them somewhere else, and
each folder has its own studies.

Only your own computer can reach this StudyLoop. If participants take part from their
computers, or colleagues share it, it has to run
[on a server](../reference/configuration.md).

## Update and remove

To update, install the `.whl` file of the
[latest release](https://github.com/idreesshaikh/StudyLoop/releases/latest) the same way. To remove it:

```bash
uv tool uninstall studyloop
```

Neither touches your studies.

## If something fails

- **`studyloop` isn't found.** Run `uv tool update-shell`, then open a new terminal.
- **The page doesn't open.** The terminal says the address, usually
  <http://127.0.0.1:8000>. If another program has that port, StudyLoop takes the next.
- **Anything else.** [Open an issue](https://github.com/idreesshaikh/StudyLoop/issues/new/choose)
  with your operating system, the output of `studyloop --version` and the message.
  Leave out participants' data.

To change StudyLoop itself, or to run it from its source, see
[Contributing](https://github.com/idreesshaikh/StudyLoop/blob/main/CONTRIBUTING.md).

## Next steps

- [Explore the example study](example-study.md) to see every page with data in it.
- [Your first study](first-study.md) goes from an empty list to a participant link.
