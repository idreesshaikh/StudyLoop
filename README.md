<p align="center">
  <img src="https://raw.githubusercontent.com/idreesshaikh/StudyLoop/main/platform/public/favicon.svg" alt="" width="96" height="96">
</p>

<h1 align="center">StudyLoop</h1>

<p align="center">Research how people work with AI, from plan to results.</p>

<p align="center">
  <a href="https://idreesshaikh.github.io/StudyLoop/demo/">Try the demo</a> ·
  <a href="#install">Install</a> ·
  <a href="#the-tools">The tools</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="https://github.com/idreesshaikh/StudyLoop/blob/main/CONTRIBUTING.md">Contributing</a>
</p>

StudyLoop is a framework of tools for studies of people at a computer, with or without AI.
In the **StudyLoop** app you plan the study in a conversation and compare what was
recorded. In between, you record the sessions with the tools that fit, such as the
**StudyGaze** app. Everything runs on your own computer, without an account.

![The design conversation beside the study's protocol](https://raw.githubusercontent.com/idreesshaikh/StudyLoop/main/docs/assets/screens/setup.webp)

## Install

On a Mac with Apple silicon, paste this into Terminal:

```sh
curl -fsSL https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyLoop
```

On Linux:

```sh
wget -qO- https://idreesshaikh.github.io/StudyLoop/install.sh | sh -s StudyLoop
```

StudyLoop is then among your apps. To look around, choose **Look at an example first**: a
finished study in which everybody is simulated.

On Windows, StudyLoop [runs in your browser](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/get-started/index.md#on-windows-studyloop-web).
[More about installing, updating and your studies' folder](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/get-started/index.md)

## Connect a model

The design conversation needs a language model of your choice: Mistral, OpenAI, Google
Gemini, any provider with the same interface, or a program such as Ollama on your own
computer. Open **Settings**, choose the provider and the model, and paste your key.
StudyLoop tries the model before it uses it.

The provider receives the text of the conversation and the summaries of the published
studies shown beside it, never recordings or participants' data. Everything else works
without a model. [Which model to choose](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/reference/model-providers.md)

## From question to results

A study has five pages, in the order you need them.

| Page | What you do |
| --- | --- |
| **Protocol** | Plan the study in a conversation, start from a template or fill in the form, then review and apply the protocol |
| **Literature** | Keep the papers behind the design |
| **Plan** | Work out how many participants the study needs |
| **Run** | Add participants, watch their sessions arrive and decide which ones count |
| **Data** | Compare the measures by condition and export everything |

What the conversation asks, every number and every warning follow
[published rules, each with its source](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/platform/how-the-assistant-plans.md), so
they are the same with every model. Similar studies come from a library of about 33,000
papers that updates itself daily.

## The tools

| Tool | What it is for | Get it |
| --- | --- | --- |
| [**StudyLoop**](https://github.com/idreesshaikh/StudyLoop/tree/main/platform) | Planning a study, following its sessions and comparing the data | [Install](#install), or [try the demo](https://idreesshaikh.github.io/StudyLoop/demo/) |
| [**StudyLoop Web**](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/get-started/index.md#on-windows-studyloop-web) | The same in a browser, for Windows and for servers | [Install](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/get-started/index.md#on-windows-studyloop-web), or [set up a server](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/reference/configuration.md) |
| [**StudyGaze**](https://github.com/idreesshaikh/StudyLoop/tree/main/studygaze) | Recording the screen, eye movements and questionnaires | [Install](https://github.com/idreesshaikh/StudyLoop/tree/main/studygaze#install) |
| [**StudyTrace**](https://github.com/idreesshaikh/StudyLoop/tree/main/studytrace) | Recording the same from the terminal | [Install](https://github.com/idreesshaikh/StudyLoop/tree/main/studytrace#install) |
| [**StudyCode**](https://github.com/idreesshaikh/StudyLoop/tree/main/extension) | Recording programming in VS Code, on each participant's own computer | [Download for VS Code](https://github.com/idreesshaikh/StudyLoop/releases/latest/download/StudyCode.vsix) |
| [**StudyBrowser**](https://github.com/idreesshaikh/StudyLoop/tree/main/studygaze/browser-extension) | Recording pages and AI chats in Chrome | Comes with StudyGaze |
| [**StudyAgent**](https://github.com/idreesshaikh/StudyLoop/tree/main/studyagent) | Recording coding agents such as Claude Code and Codex | [Install](https://github.com/idreesshaikh/StudyLoop/tree/main/studyagent#install) |

They are all in this repository. Each recorder works alone, and StudyLoop also takes
[recordings from other tools](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/reference/recorders.md) and results you enter
yourself.

## Limits

StudyLoop plans studies in which one person at a time works at a computer. Its sample
sizes depend on the assumptions shown beside them. StudyCode's signals of AI use have no
measured error rates, so they are a reason to look and not proof, and they can't show that
nobody used AI. Simulated sessions never enter a real study.
[Scope and limits](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/reference/scope.md)

## Documentation

**Guide**, at the top of every page in StudyLoop, opens the whole documentation. It is also
[in this repository](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/index.md):

- **Researchers:** [get started](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/get-started/index.md),
  [design a study](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/platform/index.md),
  [plan recruitment](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/platform/planning.md),
  [add participants](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/platform/participants.md) and
  [compare the data](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/platform/data.md)
- **Participants:** [install StudyCode](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/extension/install.md) and
  [what it records](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/extension/captured-data.md)
- **Whoever runs a server:** [run StudyLoop on a server](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/reference/configuration.md)
- **People who record with StudyGaze:** [your first session](https://github.com/idreesshaikh/StudyLoop/blob/main/studygaze/docs/first-session.md), then
  [run a study](https://github.com/idreesshaikh/StudyLoop/blob/main/studygaze/docs/running-a-study.md)
- **Developers:** [architecture](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/develop/architecture.md),
  [design decisions](https://github.com/idreesshaikh/StudyLoop/blob/main/docs/develop/decisions.md) and
  [contributing](https://github.com/idreesshaikh/StudyLoop/blob/main/CONTRIBUTING.md)

## Help, licence and citation

If something fails, [open an issue](https://github.com/idreesshaikh/StudyLoop/issues/new/choose) with your operating system, the
version of StudyLoop and the message, but without participants' data. Report
vulnerabilities through the [security policy](https://github.com/idreesshaikh/StudyLoop/blob/main/SECURITY.md).

StudyLoop is available under the [MIT License](https://github.com/idreesshaikh/StudyLoop/blob/main/LICENSE). If you use it in research,
[cite it](https://github.com/idreesshaikh/StudyLoop/blob/main/CITATION.cff) with the version you ran.
