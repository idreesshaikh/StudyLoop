# Add a recorder

A recorder is any tool that writes down what happens: a browser extension, an editor plugin, a logger you
already use. Give it one folder in the session, and its events stand on the same clock as the video, the gaze
and the questionnaires, in StudyGaze, StudyTrace and StudyLoop. None of them runs a recorder's code: a recorder is a
folder of data.

Something that only has to say which picture was shown when needs no recorder: StudyGaze's **Import Trials…** reads a
table with a time and a name.

## The folder

```text
recordings/P01/S01/
  studyhelp/
    recorder.json
    events.jsonl
```

`recorder.json` says what the recorder is and what it records:

```json
{
  "contract": 1,
  "recorder": "studyhelp",
  "title": "StudyHelp",
  "version": "1.0.0",
  "captures": ["When the participant opened the help panel, and for how long."],
  "content": "metadata-only",
  "events": ["events.jsonl"],
  "files": {"notes.md": "Readable notes"}
}
```

- `recorder` is the folder's name: lower case letters, digits and hyphens.
- `captures` are plain sentences for the consent form. StudyGaze shows them before the participant agrees.
- `content` says what is kept of text the participant typed or read: `metadata-only` (none), `redacted` (known
  secrets masked) or `full`.
- `events` lists the event files, `files` any others a reviewer may open. Both are optional.

Each line of an events file is one Study Event:

```json
{"v": 6, "ts": "2026-12-23T14:05:09.120Z", "sessionId": "P01-S01", "participantId": "P01",
 "condition": "assisted", "taskId": "t1", "seq": 0, "type": "help_opened", "payload": {"seconds": 4},
 "source": "studyhelp"}
```

- `ts` needs a time zone. Add `mono`, milliseconds since the session started, if the recorder has a clock that
  doesn't jump.
- `condition` and `taskId` are empty when the session has none.
- `seq` counts from 0 in each file. A gap is reported as lost data.
- `source` is the recorder's name, or `<recorder>-<stream>` for a second file.
- `type` is lower snake case. Everything else goes in `payload`.

The JSON Schemas are in `protocol/src/protocol/schema/`, and a running StudyLoop serves them at `/schemas/event` and
`/schemas/recorder`. These names are taken: `browser`, `agent`, `vscode`, `studycode`, `event`, `foreground`, `ide`, `gaze`,
`derived`, `metrics`, `logs`, `raw`, `activitywatch`, `studyagent`, `studybrowser` and every name that starts with
`studytrace`.

## Bring in a tool that records by itself

Run the tool beside StudyGaze and write the folder afterwards. [SearchLog](https://github.com/peanutH/SearchLog-chromium-extension)
([paper](https://arxiv.org/abs/2606.05040)), for example, records web searches with their results. This is all it takes:

```python
"""Brings a SearchLog recording into a session: searchlog.py SEARCHLOG_FOLDER SESSION_FOLDER"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

log, session = map(Path, sys.argv[1:])
about = json.loads((session / "metadata.json").read_text("utf-8"))
start, end = about["created_unix_ms"], about["ended_unix_ms"]
study = session / "studygaze-study.json"
condition = (
    json.loads(study.read_text("utf-8")).get("condition", "") if study.exists() else ""
)

folder = session / "searchlog"
folder.mkdir()
manifest = {
    "contract": 1,
    "recorder": "searchlog",
    "title": "SearchLog",
    "version": "1.0",
    "captures": [
        "Web searches with their results, tabs, clicks, scrolling and typed words."
    ],
    "content": "full",
    "events": ["events.jsonl"],
}
(folder / "recorder.json").write_text(json.dumps(manifest), "utf-8")

rows = json.loads((log / "session.json").read_text("utf-8"))
with (folder / "events.jsonl").open("w", encoding="utf-8") as file:
    for seq, row in enumerate(row for row in rows if start <= row["timestamp"] <= end):
        ms = row.pop("timestamp")
        file.write(
            json.dumps(
                {
                    "v": 6,
                    "seq": seq,
                    "source": "searchlog",
                    "ts": datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(),
                    "participantId": about["participant"],
                    "sessionId": f"{about['participant']}-{about['session']}",
                    "condition": condition,
                    "taskId": "",
                    "type": row.get("action") or row["event"],
                    "payload": row,
                }
            )
            + "\n"
        )
```

Then `studytrace timeline P01 S01` puts the events on the session's timeline and lists every problem it finds. The
consent text has to name what the tool records, because StudyGaze didn't know about it.
[ActivityWatch](https://activitywatch.net) needs no code: `studytrace activitywatch P01 S01` does the same for it.

## Join a session while it records

**A tool that can write files** watches the session folder. It holds `session.json` while StudyTrace records: write events
while that file says `startup_in_progress: false`, and stop when `end_flash_attempted` becomes true or the file is gone.
The participant, session and start time are in it, the condition and task in `studygaze-study.json`.

**A tool that can't**, such as a browser extension, connects to StudyGaze at `ws://127.0.0.1:8765` with the token from
StudyGaze's settings. The handshake is StudyBrowser's (`studygaze/browser-extension/src/ws-auth.ts`). After it:

1. Send `{"type": "hello", "recorder": <recorder.json>}`. StudyGaze answers `joined`, or `error` and closes, and lists the
   recorder with its `captures`. The researcher ticks it once the participant agrees.
2. When recording starts, StudyGaze sends `{"type": "session", "recording": true, "participantId", "sessionId",
   "condition", "taskId"}`, and `{"type": "session", "recording": false}` when it stops.
3. While it records, send `{"type": "events", "events": [{"type": "help_opened", "payload": {...}}]}`, at most 1,000 events a
   message. StudyGaze fills in the rest and writes the folder. What breaks the format comes back as `{"type": "rejected",
   "count", "reason"}`.
4. If the connection drops, connect and send the same `hello` again. StudyGaze goes on writing the same file and reports
   the gap when the session stops.

StudyGaze holds each recorder to its `content`. A `metadata-only` one may send numbers, true or false and up to 16 single
words an event; text is refused.
