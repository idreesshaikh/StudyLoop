import json

from studytrace.ide_plugins import ide_rows, ide_warnings


def session(tmp_path):
    folder = tmp_path / "P003" / "S02"
    folder.mkdir(parents=True)
    (folder / "metadata.json").write_text(
        json.dumps(
            {
                "participant": "P003",
                "session": "S02",
                "created_unix_ms": 1000,
                "ended_unix_ms": 9000,
                "vscode_enabled": True,
            }
        )
    )
    (folder / "studygaze-study.json").write_text(json.dumps({"taskId": "map", "condition": "A"}))
    return folder


def event(**kwargs):
    return {
        "ts": "1970-01-01T00:00:02.500Z",
        "v": 6,
        "sessionId": "P003-S02",
        "mono": 1200,
        "seq": 0,
        "participantId": "P003",
        "taskId": "map",
        "condition": "A",
        "type": "cursor",
        "payload": {"file": "doc-1", "line": 8, "text": "private"},
        **kwargs,
    }


def test_paired_ide_rows_gap_and_crash(tmp_path):
    folder = session(tmp_path)
    assert ide_warnings(folder) == ["VS Code recorded nothing"]
    (folder / "vscode").mkdir()
    file = folder / "vscode/events.jsonl"
    file.write_text(json.dumps(event()) + "\n")
    assert not ide_warnings(folder)
    assert list(ide_rows(folder, 1000, 9000)) == [
        (2500, "vscode", "cursor", '{"line": 8, "file": "doc-1"}', "wall_clock")
    ]
    with file.open("a") as out:
        out.write(json.dumps(event(seq=2)) + "\n{")
    assert ide_warnings(folder) == ["vscode sequence gap at row 2", "Invalid vscode row 3"]
    assert not list(ide_rows(folder, 3000, 9000))


def test_studycode_rows_beside_a_session_keep_their_counts_and_words(tmp_path):
    # What StudyCode's follow mode writes: StudyCode's event types, files as anonymous IDs, source "studycode".
    folder = session(tmp_path)
    (folder / "vscode").mkdir()
    rows = [
        event(
            seq=0,
            type="edit_burst",
            source="studycode",
            payload={"file": "doc-1", "charsAdded": 40, "durationMs": 900, "origin": "ai", "path": "/Users/x"},
        ),
        event(
            seq=1,
            type="ai_suggestion",
            source="studycode",
            payload={"suggestionId": "s-1", "action": "accepted", "charCount": 40, "lineCount": 2},
        ),
        event(
            seq=2,
            type="clipboard_paste",
            source="studycode",
            payload={"charCount": 12, "lineCount": 1, "msSinceInternalCopy": 3000, "targetFile": "doc-2"},
        ),
        event(
            seq=3,
            type="attention",
            source="studycode",
            payload={"file": "doc-1", "startLine": 3, "endLine": 9, "focusMs": 2000, "mode": "reading"},
        ),
        event(seq=4, type="behavior_sensor_error", source="studycode", payload={"source": "focus", "count": 1}),
    ]
    (folder / "vscode/events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert not ide_warnings(folder)
    details = [(kind, json.loads(detail)) for _, _, kind, detail, _ in ide_rows(folder, 1000, 9000)]
    assert details == [
        ("edit_burst", {"charsAdded": 40, "durationMs": 900, "file": "doc-1", "origin": "ai"}),
        ("ai_suggestion", {"charCount": 40, "lineCount": 2, "action": "accepted"}),
        ("clipboard_paste", {"charCount": 12, "lineCount": 1, "msSinceInternalCopy": 3000, "targetFile": "doc-2"}),
        ("attention", {"startLine": 3, "endLine": 9, "focusMs": 2000, "file": "doc-1", "mode": "reading"}),
        ("behavior_sensor_error", {}),
    ]
    heartbeat = event(seq=5, type="heartbeat", source="studycode", payload={"state": "idle"})
    with (folder / "vscode/events.jsonl").open("a") as out:
        out.write(json.dumps(heartbeat) + "\n")
    assert json.loads(list(ide_rows(folder, 1000, 9000))[-1][3]) == {"state": "idle"}
