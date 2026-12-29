# Software decision

## What we chose

Use the Tobii Pro Spark with Titta/PsychoPy for calibration, StudyTrace, our Python recorder, for gaze and screen recording, and CodeGRITS in the JetBrains IDE when code-level tracking is needed. Together, these tools capture the screen, gaze and IDE activity as separate data streams.

CodeGRITS adds IDE actions and approximate gaze locations in source code. StudyTrace keeps its XML output separate from the original screen recording and produces a separate timestamped timeline. The setup still needs a successful pilot and quality checks before collecting study data.

## Why not the alternatives?

- **OpenSesame:** a useful graphical experiment builder, especially for controlled trials. This workflow records activity in an existing IDE. [OpenSesame](https://osdoc.cogsci.nl/current)
- **PyGaze:** a flexible Python toolbox for eye-tracking experiments. It does not by itself provide the IntelliJ code and interaction data needed here. [PyGaze](https://www.pygaze.org/about/)
- **iTrace:** a serious alternative for eye tracking in programming studies. Tobii lists integrations for Eclipse, Visual Studio, Atom and Chrome; our current workflow uses a JetBrains IDE with CodeGRITS. It deserves a separate evaluation if the IDE changes. [Tobii's list](https://www.tobii.com/company/this-is-tobii/open-source-software-for-research)
- **GAZEAIDE:** an open-source research prototype from JetBrains Research (Albarazi et al., 2026, [arXiv:2611.27614](https://arxiv.org/abs/2611.27614)). It estimates gaze with a webcam; an IntelliJ plugin records work in the editor and a browser companion records assistant conversations, and its calibration reports vertical error relative to the editor's line height. It is built to collect gaze as context for an AI assistant, and its authors write that "line-level attribution during natural reading remains to be evaluated". Its input modes are a webcam, a mouse proxy and a simulation, so it does not replace Tobii gaze here; its line-height check is the same idea as StudyTrace's code-line figures.
- **PsychoPy and Titta:** these are not rejected; StudyTrace already uses them for calibration and tracker control. They do not replace the IDE-specific data collected by CodeGRITS. [Tobii's list](https://www.tobii.com/company/this-is-tobii/open-source-software-for-research)

These are provisional choices, not a claim that the alternatives are worse. Tobii lists OpenSesame, PyGaze, iTrace, PsychoPy and Titta among its compatible open-source research tools. A side-by-side pilot is needed before saying which is easier or more reliable for this workflow.

StudyTrace uses Tobii's device SDK as well as open-source tools; this does not imply that every dependency or component is open source.
