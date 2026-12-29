from pathlib import Path

import pytest

from studytrace.paths import SessionExistsError, create_session_dir, studyloop_participant, validate_ids


@pytest.mark.parametrize(
    "participant,session",
    [
        ("P1", "S01"),
        ("Alice", "S01"),
        ("P001", "S1"),
        ("p001", "S01"),
        ("P001", "S"),
        ("P001x", "S01"),
        ("P\u0660\u0667", "S01"),
        ("P\uff10\uff17", "S01"),
        ("P01", "S\u0660\u0661"),
    ],  # digits the export cannot read
)
def test_validate_ids_rejects(participant, session):
    with pytest.raises(ValueError):
        validate_ids(participant, session)


def test_validate_ids_accepts_pseudonymous_ids():
    validate_ids("P01", "S01")  # StudyLoop's spelling
    validate_ids("P001", "S01")  # must not raise
    validate_ids("P1000", "S100")  # no cap at 999 participants or 99 sessions


def test_studyloop_spelling():
    assert [studyloop_participant(p) for p in ("P01", "P001", "P0007", "P100", "Alice")] == [
        "P01",
        "P01",
        "P07",
        "P100",
        "Alice",
    ]
    assert studyloop_participant("P" + "0" * 3 + "7" * 5000) == "P" + "7" * 5000  # past int()'s 4,300-digit limit


def test_one_participant_keeps_one_folder(tmp_path: Path):
    create_session_dir(tmp_path, "P07", "S01")
    with pytest.raises(ValueError, match="use P07"):
        create_session_dir(tmp_path, "P007", "S02")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["P07"]
    assert create_session_dir(tmp_path, "P07", "S02") == tmp_path / "P07" / "S02"
    assert create_session_dir(tmp_path, "P70", "S01") == tmp_path / "P70" / "S01"


def test_create_session_dir_makes_expected_layout(tmp_path: Path):
    d = create_session_dir(tmp_path, "P001", "S01")
    assert d == tmp_path / "P001" / "S01"
    for sub in ("gaze", "derived", "codegrits_raw"):
        assert (d / sub).is_dir()


def test_create_session_dir_refuses_existing_and_leaves_files_untouched(tmp_path: Path):
    d = create_session_dir(tmp_path, "P001", "S01")
    chunk = d / "gaze" / "chunk_000001.npz"
    chunk.write_bytes(b"precious raw data")
    with pytest.raises(SessionExistsError):
        create_session_dir(tmp_path, "P001", "S01")
    assert chunk.read_bytes() == b"precious raw data"


def test_session_exists_error_is_a_file_exists_error():
    assert issubclass(SessionExistsError, FileExistsError)


def test_second_session_of_same_participant_is_allowed(tmp_path: Path):
    create_session_dir(tmp_path, "P001", "S01")
    assert create_session_dir(tmp_path, "P001", "S02") == tmp_path / "P001" / "S02"


def test_reuse_allowed_when_only_calibration_exists(tmp_path: Path):
    d = tmp_path / "P001" / "S01"
    d.mkdir(parents=True)
    (d / "calibration.json").write_text("{}")
    assert create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True) == d
    assert (d / "calibration.json").read_text() == "{}"  # never touched
    assert (d / "gaze").is_dir()  # layout completed
    # the folder (now with empty standard subfolders) can still be reused
    assert create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True) == d


@pytest.mark.parametrize("name", ["session.json", "metadata.json", "screen.mov", "events.jsonl"])
def test_reuse_refused_when_anything_else_exists(tmp_path: Path, name: str):
    d = tmp_path / "P001" / "S01"
    d.mkdir(parents=True)
    (d / "calibration.json").write_text("{}")
    (d / name).write_text("x")
    with pytest.raises(SessionExistsError):
        create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True)


def test_reuse_refused_when_gaze_chunks_exist(tmp_path: Path):
    d = create_session_dir(tmp_path, "P001", "S01")
    (d / "gaze" / "chunk_000001.npz").write_bytes(b"x")
    with pytest.raises(SessionExistsError):
        create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True)


def test_invalid_ids_do_not_create_anything(tmp_path: Path):
    with pytest.raises(ValueError):
        create_session_dir(tmp_path, "Alice", "S01")
    assert list(tmp_path.iterdir()) == []


def test_reuse_allowed_when_calibration_raw_images_exist(tmp_path: Path):
    d = tmp_path / "P001" / "S01"
    (d / "calibration_raw").mkdir(parents=True)
    (d / "calibration.json").write_text("{}")
    (d / "calibration_raw" / "validation_1.png").write_bytes(b"png")
    assert create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True) == d
    assert (d / "calibration_raw" / "validation_1.png").read_bytes() == b"png"  # untouched


def test_reuse_allowed_with_studygaze_condition_metadata(tmp_path: Path):
    d = tmp_path / "P001" / "S01"
    d.mkdir(parents=True)
    (d / "calibration.json").write_text("{}")
    (d / "studygaze-study.json").write_text('{"condition": "A"}')
    (d / "questionnaires.jsonl").write_text("{}\n")
    assert create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True) == d
    assert (d / "studygaze-study.json").read_text() == '{"condition": "A"}'
    assert (d / "gaze").is_dir()


def test_reuse_allowed_when_only_calibration_and_process_logs_exist(tmp_path: Path):
    d = tmp_path / "P001" / "S01"
    (d / "logs").mkdir(parents=True)
    (d / "calibration.json").write_text("{}")
    (d / "logs" / "recorder.log").write_text("failed to start")
    assert create_session_dir(tmp_path, "P001", "S01", allow_calibration_only=True) == d
    assert (d / "calibration.json").read_text() == "{}"
