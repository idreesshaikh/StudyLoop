# Give participants StudyCode

A participant needs two things: the StudyCode extension installed in VS Code, and the
link you created on the **Run** tab. This page covers what to send, what happens
when they connect, and the settings worth deciding before you send anything.

## What to send

1. **StudyCode.** Participants install a `.vsix` file with **Extensions: Install from
   VSIX…**, as described in [Install and connect](../extension/install.md). VS Code
   lists it as **StudyCode**. It is not on the VS Code Marketplace, so a
   link cannot install it.
2. **Their link.** Each participant gets their own.

**Copy invitation**, on the Run tab, copies one message with both: where to
download the latest GitHub release, how to install it, the personal link that
opens VS Code, and a line to paste into **StudyCode: Connect to Study** if the link
does nothing. To send only the link, choose **Copy link only** in the row's **⋯**
menu.

!!! warning "Check which StudyCode build you send"
    The latest release, `v1.0.1`, is still StudyCode's predecessor TERN. VS Code
    lists it as **TERN: Telemetry for Engineering & Reasoning Norms**, its commands
    start with **TERN:**, and it has neither the task-folder download nor
    **Disconnect from Study**. Until StudyCode 1.0.0 is released, send a VSIX built
    from the current source instead of the release the invitation links to; see
    [Build StudyCode from source](#build-studycode-from-source).

## What happens when they connect

StudyCode redeems the link, shows the consent statement written from your protocol and
waits for **I consent** before anything is recorded. The list then shows the link
as **Connected**, and **Sending data** once events arrive. The participant starts a
session when ready; see [Run a session](../extension/using.md).

- **Per participant** links can be used again. **Per session** links work once, and
  StudyCode redeems a link before it shows the consent statement. A participant who
  declines has used up a per-session link, so create a new one if they change their
  mind.
- Every link expires after 30 days.
- The protocol decides capture. A link keeps the protocol it was issued under, and
  StudyCode does not ask for consent again, so settle the protocol before you send
  links. See [Changing the protocol later](protocol-draft.md#changing-the-protocol-later).

## The study folder

A link can open the task's folder in VS Code right after consent. Set the **Study
folder** once for the study, in the **Create participant links** dialog, in one of
two ways:

- **A path** that already exists on participants' computers, such as
  `~/study-task`, `/home/participant/study-task`, `C:\study\task` or a `file://`
  address. **Create** saves it, and stops with a message if the path cannot
  work. Use this when you deliver the task separately.
- **A zip** of the folder, up to 50 MB. Choose **Upload zip…**. StudyCode downloads it
  with the participant's own credential, checks it against the uploaded file,
  unpacks it into its own storage and opens it. A zip with one top-level folder
  opens that folder. The remove button beside the folder clears the setting.

Without a study folder, StudyCode uses the task's `materials` value from the protocol
when it is an absolute path. StudyCode never downloads a repository from a URL.

If the folder cannot be opened, the connection and consent still succeed. The participant
sees the reason, with **Open Folder…** and **Try again**. That happens when the path
is relative or a web address, does not exist on that computer, the download fails
or does not match, VS Code cannot open it, or the participant uses VS Code for the
web. In a WSL, SSH or container window the path is checked, and a zip unpacked, on
that window's machine, so a WSL path must be a Linux path such as
`/home/participant/task`. Links open desktop VS Code only; `vscode-insiders://`
links are not generated.

## Use HTTPS for a server on another machine

StudyCode accepts `http://` and `https://` study servers. Events travel unencrypted over
`http://`, so use it only on your own machine. See
[Configuration](../reference/configuration.md).

## Build StudyCode from source

The extension lives in `extension/` and needs Node.js 22.

```bash
cd extension
npm ci
npm run package   # runs every check, then writes studycode-<version>.vsix
code --install-extension studycode-<version>.vsix
```

To work on StudyCode itself, open `extension/` in VS Code and press ++f5++. An Extension
Development Host window opens with StudyCode loaded and unpaired. `npm run check` runs
the type check, lint, format check and unit tests, which need no VS Code.

## Next steps

- [Review sessions](sessions.md) as data arrives
- [StudyCode for participants](../extension/index.md), the guide to send them
