# Install StudyLoop

StudyLoop runs on your own computer and needs no account. On a Mac and on Linux it is an
app. On Windows it opens in your browser.

To look around without installing anything, [try the demo](https://idreesshaikh.github.io/StudyLoop/demo/).

## On a Mac

You need a Mac with Apple silicon. Open **Terminal** and paste:

```bash
curl -fsSL https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyLoop
```

This downloads StudyLoop, puts it into your Applications folder and opens it.

??? note "Without the terminal"

    Download [StudyLoop.dmg](https://github.com/idreesshaikh/StudyLoop/releases/latest/download/StudyLoop.dmg),
    open it and drag StudyLoop to Applications. The first time you open it, macOS says that
    it can't check the app, because it isn't registered with Apple. Choose **Done**, then
    **System Settings → Privacy & Security → Open Anyway**.

## On Linux

You need an Intel or AMD processor. Paste into a terminal:

```bash
wget -qO- https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyLoop
```

StudyLoop is then in the list of apps, for you alone and without a password. To install it
for everybody on a computer with Ubuntu or Debian, use
[StudyLoop.deb](https://github.com/idreesshaikh/StudyLoop/releases/latest/download/StudyLoop.deb) instead.

## On Windows: StudyLoop Web

This is the same StudyLoop in your browser. It works on a Mac and on Linux, too.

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

Leave the terminal open while you work, and stop StudyLoop there with ++ctrl+c++.

## Look at a finished study first

StudyLoop opens with an empty list of studies. **Look at an example first** shows a
finished one with simulated participants, later also under **File → Open Example Study**. It
is deleted when you close it, and never mixes with your own studies. In the browser version,
the button leads to the demo on the website, and `studyloop example` opens the example on
your computer.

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
| Eye movements, the screen and questionnaires, with you beside the participant | **StudyGaze** | An app for Mac and Linux ([install](https://github.com/idreesshaikh/StudyLoop/tree/main/studygaze#install), [your first session](https://github.com/idreesshaikh/StudyLoop/blob/main/studygaze/docs/first-session.md)) |
| The same, started from scripts | **StudyTrace** | The terminal of a Mac ([install](https://github.com/idreesshaikh/StudyLoop/tree/main/studytrace#install)) |
| Programming in VS Code, on each participant's own computer | **StudyCode** | An extension that [participants install](../extension/install.md) |

StudyGaze and StudyTrace work without StudyLoop, too. The other way round, StudyLoop
takes [recordings from any tool](../reference/recorders.md) that writes its file format,
and results you enter yourself.

## Your studies

They are kept in one folder, `StudyLoop` in your home folder. Copy it while StudyLoop is
closed and you have a backup. The app and the browser version use the same folder.
`studyloop --folder PATH` keeps the studies of the browser version somewhere else.

Only your own computer can reach this StudyLoop. If participants take part from their
computers, or colleagues share it, it has to run
[on a server](../reference/configuration.md).

## Update and remove

To update, quit StudyLoop and install it again the same way. To remove it, move the app to
the Trash. On Linux, delete `StudyLoop` in `~/.local/share` and `studyloop.desktop`
in `~/.local/share/applications`. For the browser version, the command is
`uv tool uninstall studyloop`.

None of this touches your studies.

## If something fails

- **`studyloop` isn't found.** Run `uv tool update-shell`, then open a new terminal.
- **The page doesn't open in your browser.** The terminal says the address, usually
  <http://127.0.0.1:8000>. If another program has that port, StudyLoop takes the next.
- **Anything else.** [Open an issue](https://github.com/idreesshaikh/StudyLoop/issues/new/choose)
  with your operating system, the version of StudyLoop and the message. Leave out
  participants' data.

To change StudyLoop itself, or to run it from its source, see
[Contributing](https://github.com/idreesshaikh/StudyLoop/blob/main/CONTRIBUTING.md).

## Next steps

- [Explore the example study](example-study.md) to see every page with data in it.
- [Your first study](first-study.md) goes from an empty list to a participant link.
