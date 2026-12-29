import * as vscode from 'vscode';
import {
  FollowedSession,
  FollowSink,
  readFollowedSession,
} from '../core/followedSession';
import { Recorder } from '../core/recorder';
import { BehaviorCapture } from './behavior';
import { workspaceRelativePath } from './workspacePath';

/**
 * Follow mode: StudyCode records VS Code beside a StudyGaze or StudyTrace
 * recording, into that session's `vscode/` folder, and stops when the
 * recording stops. It asks no questions and shows no prompts: the recording's
 * own consent covers it, and StudyGaze names VS Code events in its plan.
 */

interface Following {
  followed: FollowedSession;
  sink: FollowSink;
  recorder: Recorder;
  capture: BehaviorCapture;
  disposables: vscode.Disposable[];
  timer: ReturnType<typeof setInterval>;
  /** Stops recording events; the file stays open for the capture's flush. */
  silence: () => void;
}

const CONTEXT = 'studycode.sessionActive';

export class FollowController implements vscode.Disposable {
  private active?: Following;
  private starting = false;

  /** `busy` is true while a StudyCode study session runs; `changed` runs when following starts or stops. */
  constructor(
    private readonly busy: () => boolean,
    private readonly changed: () => void = () => {},
  ) {}

  get following(): boolean {
    return this.active !== undefined || this.starting;
  }

  /** The followed recording, such as P44/S01, and the file its events go to. */
  get followed(): { label: string; file: string } | undefined {
    const active = this.active;
    return active
      ? {
          label: `${active.followed.participant}/${active.followed.session}`,
          file: active.sink.file,
        }
      : undefined;
  }

  /** The running capture, for the clipboard and suggestion wrappers. */
  get capture(): BehaviorCapture | undefined {
    return this.active?.capture;
  }

  /** Follows the session in this folder, or asks for one. */
  async start(session?: string): Promise<void> {
    if (this.following) {
      void vscode.window.showInformationMessage(
        'StudyCode is already following a recording.',
      );
      return;
    }
    if (this.busy()) {
      void vscode.window.showWarningMessage(
        'A StudyCode study session is running. End it before following a recording.',
      );
      return;
    }
    if (
      !vscode.workspace.isTrusted ||
      vscode.env.remoteName ||
      !vscode.workspace.workspaceFolders?.length
    ) {
      void vscode.window.showWarningMessage(
        'Open the task folder in a trusted local window first.',
      );
      return;
    }
    this.starting = true;
    try {
      const [folder] = session
        ? [vscode.Uri.file(session)]
        : ((await vscode.window.showOpenDialog({
            canSelectFiles: false,
            canSelectFolders: true,
            canSelectMany: false,
            title: 'The running session, such as recordings/P44/S01',
            openLabel: 'Follow This Recording',
          })) ?? []);
      if (!folder || folder.scheme !== 'file') return;
      let followed: FollowedSession;
      try {
        followed = readFollowedSession(folder.fsPath);
      } catch (err) {
        void vscode.window.showWarningMessage(
          `${(err as Error).message} Choose the folder of a running session with VS Code events on.`,
        );
        return;
      }
      const label = `${followed.participant}/${followed.session}`;
      const answer = await vscode.window.showInformationMessage(
        `Record VS Code for ${label}?`,
        {
          modal: true,
          detail:
            'StudyCode writes to this session on this computer only: window focus, ' +
            'the caret and the visible lines, the sizes of edits, pastes and saves, ' +
            'and AI suggestions accepted or dismissed, with each file named by an ' +
            'anonymous number. No file names, paths or code. It stops when the ' +
            'recording stops.',
        },
        'Start',
      );
      if (answer !== 'Start') return;
      this.begin(followed, label);
    } catch (err) {
      this.stop('failed');
      void vscode.window.showErrorMessage(
        `StudyCode could not follow the recording: ${(err as Error).message}`,
      );
    } finally {
      this.starting = false;
    }
  }

  private begin(followed: FollowedSession, label: string): void {
    // Fails when vscode/ exists: one recording is followed once.
    const sink = new FollowSink(
      followed,
      undefined,
      undefined,
      String(
        vscode.extensions.getExtension('idreesrazak.studycode')?.packageJSON
          ?.version ?? '',
      ),
    );
    const recorder = new Recorder(
      sink,
      {
        sessionId: `${followed.participant}-${followed.session}`,
        participantId: followed.participant,
        condition: followed.condition,
        taskId: followed.taskId,
      },
      {
        monoOffsetMs: Math.max(0, Date.now() - followed.startUnixMs),
        onSinkError: () => this.stop('failed'),
      },
    );
    let live = true;
    const record = (type: string, payload: Record<string, unknown>): void => {
      if (live) recorder.record(type, payload);
    };
    const status = vscode.window.createStatusBarItem(
      vscode.StatusBarAlignment.Left,
      1000,
    );
    status.text = `$(record) StudyCode · ${label}`;
    status.tooltip = 'Recording VS Code with this session. Click to stop.';
    status.command = 'studycode.stopFollowing';
    status.show();
    const disposables: vscode.Disposable[] = [
      status,
      vscode.window.onDidChangeTextEditorSelection((e) => {
        const pos = e.selections[0]?.active;
        const file = workspaceRelativePath(e.textEditor.document.uri);
        if (pos && file) {
          record('cursor', { line: pos.line, column: pos.character, file });
        }
      }),
      vscode.workspace.onDidChangeWorkspaceFolders(() => this.stop('ended')),
    ];
    this.active = {
      followed,
      sink,
      recorder,
      // Every language, as the recording covers the whole screen.
      capture: new BehaviorCapture({ record }, []),
      disposables,
      timer: setInterval(() => {
        if (!sink.recording()) this.stop('ended');
        else void recorder.flush();
      }, 1_000),
      silence: () => {
        live = false;
      },
    };
    void vscode.commands.executeCommand('setContext', CONTEXT, true);
    this.changed();
  }

  stop(reason: 'user' | 'ended' | 'failed' = 'user'): void {
    const active = this.active;
    if (!active) return;
    clearInterval(active.timer);
    // The capture flushes its open burst and region into the file first.
    try {
      active.capture.dispose();
    } catch {
      reason = 'failed';
    }
    active.silence();
    this.active = undefined;
    for (const d of active.disposables) d.dispose();
    try {
      active.sink.dispose();
    } catch {
      reason = 'failed';
    }
    void vscode.commands.executeCommand('setContext', CONTEXT, false);
    this.changed();
    const label = `${active.followed.participant}/${active.followed.session}`;
    if (reason === 'failed') {
      void vscode.window.showErrorMessage(
        `StudyCode stopped recording ${label}: a write failed. Check the disk and the session's vscode/events.jsonl.`,
      );
    } else {
      void vscode.window.showInformationMessage(
        reason === 'ended'
          ? `The recording of ${label} stopped, and StudyCode with it.`
          : `StudyCode stopped recording ${label}.`,
      );
    }
  }

  dispose(): void {
    this.stop('user');
  }
}
