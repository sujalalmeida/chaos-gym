import pytest
from fastapi.testclient import TestClient

from chaosgym.api import create_app
from chaosgym.refund.experiment import run_refund_experiment
from chaosgym.reporting import write_report


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as api:
        yield api


def test_list(client, tmp_path):
    assert client.get("/runs").json()["runs"] == []
    assert not list(tmp_path.iterdir())
    for variant in ("protected", "unsafe"):
        run = run_refund_experiment(variant)
        write_report(run, tmp_path)
    response = client.get("/runs?status=failed&limit=1")
    assert response.headers["cache-control"] == "no-store"
    assert [row["run_id"] for row in response.json()["runs"]] == [run.run_id]
    assert client.get("/runs?limit=1001").status_code == 422
    assert client.get("/runs?offset=99999999999999999999").status_code == 422
    assert client.get("/runs", headers={"Host": "other.example"}).status_code == 400
    assert client.post("/runs").status_code == 405
    (tmp_path / "history.sqlite3").write_bytes(b"broken index")
    assert client.get("/runs").status_code == 503


def test_detail(client, tmp_path):
    run = run_refund_experiment("unsafe")
    url = f"/runs/{run.run_id}"
    assert client.get(url).status_code == 404
    assert client.get("/runs/bad").status_code == 422
    write_report(run, tmp_path)
    (tmp_path / "history.sqlite3").unlink()
    assert client.get(url).json()["status"] == "failed"
    (tmp_path / run.run_id / "report.json").write_text("private-data")
    response = client.get(url)
    assert response.status_code == 422
    assert "private-data" not in response.text
