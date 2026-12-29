"""Results from a table: a row per session, or many that are added up."""

import pytest

from studytrace.results import read

NAMES = ["Errors", "Finished?"]


@pytest.fixture
def root(tmp_path):
    for session in ("P007/S01", "P007/S02", "P08/S01"):
        folder = tmp_path / "recordings" / session
        folder.mkdir(parents=True)
        (folder / "metadata.json").write_text("{}")
    return tmp_path / "recordings"


def _table(tmp_path, text):
    path = tmp_path / "table.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_row_per_session_is_its_results(root, tmp_path):
    table = "\ufeffParticipant;Session;errors;Note;finished?\nP07;S01;3,5;good;yes\nP07;S02;;–;\nP08;S01;0;;no\nP09;S01;1;;\n"
    assert read(_table(tmp_path, table), root, NAMES) == {
        "sessions": [
            {"participant": "P007", "session": "S01", "values": {"Errors": 3.5, "Finished?": 1.0}},
            {"participant": "P08", "session": "S01", "values": {"Errors": 0.0, "Finished?": 0.0}},
        ],
        "added": False,
        "unknown": ["P09 S01"],
        "missing": [],
    }


def test_a_column_needs_no_range_and_no_question_mark(root, tmp_path):
    """“Score (out of 20)” stands above its column as “Score”, unless another result is called that as well."""
    names = ["Detailed requests (out of 40)", "Pasted /40", "Finished?", "Score (0 to 5)", "Score (out of 9)"]
    table = "participant,session,Detailed requests,pasted,Finished,Score,Score (out of 9)\nP08,S01,3,2,x,4,7\n"
    found = read(_table(tmp_path, table), root, names)
    assert found["sessions"][0]["values"] == dict(zip([*names[:3], names[4]], (3, 2, 1, 7), strict=True))
    assert found["missing"] == ["Score (0 to 5)"]


def test_several_rows_of_a_session_are_added_up(root, tmp_path):
    """One row per prompt, whose words can hold line breaks: an empty cell counts nothing, and nothing is a result."""
    table = 'participant,session,prompt,Errors\nP07,S01,"a, or\nb?",x\nP07,S01,c,1\nP07,S01,d,\nP08,S01,e,\n'
    found = read(_table(tmp_path, table), root, NAMES)
    assert found["added"] is True
    assert [row["values"] for row in found["sessions"]] == [{"Errors": 2.0}, {"Errors": 0}]


@pytest.mark.parametrize(
    ("table", "problem"),
    [
        ("name,Errors\nP07,1\n", "no column “participant”"),
        ("participant,session,Notes\nP07,S01,1\n", "no column named like a result of this study: Errors, Finished\\?"),
        ("participant,Errors\nP07,1\n", "needs a column “session”: P07 has several"),
        ("participant,session,Errors\nP07,S01,many\n", "row 2: “many” is not a number \\(Errors\\)"),
        ("", "no column “participant”"),
    ],
)
def test_what_cannot_be_read_is_said(root, tmp_path, table, problem):
    with pytest.raises(ValueError, match=problem):
        read(_table(tmp_path, table), root, NAMES)


def test_one_session_each_needs_no_session_column(root, tmp_path):
    assert read(_table(tmp_path, "participant,Errors\nP08,4\n"), root, NAMES)["sessions"] == [
        {"participant": "P08", "session": "S01", "values": {"Errors": 4.0}}
    ]
