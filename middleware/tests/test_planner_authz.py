import pytest
from study_helpers import make_study


@pytest.fixture
def client(token_client):
    return token_client


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "plan", None),
        (
            "post",
            "plan",
            {
                "design": "within-subjects",
                "test": "wilcoxon",
                "measure_id": "completion-time",
            },
        ),
        ("post", "pilot-variance", {}),
        ("get", "control-arm-audit", None),
        ("post", "sessions/private/annotation", {"pilot": True, "reason": "test"}),
        (
            "post",
            "audit-calibration",
            {"labels": {"private": True}, "source": "independent test fixture"},
        ),
        ("get", "lineage", None),
        ("get", "design-card", None),
        ("get", "outcome-checks", None),
    ],
)
def test_planner_routes_need_the_credential(client, method, path, body):
    study = make_study(client, "alice")
    request = getattr(client, method)
    kwargs = {"json": body} if body is not None else {}
    url = f"/studies/{study}/{path}"
    assert request(url, **kwargs).status_code == 401
