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


def test_trace(client, tmp_path):
    run = run_refund_experiment("unsafe")
    write_report(run, tmp_path)
    url = f"/runs/{run.run_id}/events"
    page = client.get(url + "?limit=1&offset=1").json()
    assert page["total"] == len(run.events)
    assert [e["event_id"] for e in page["events"]] == [run.events[1].event_id]
    fault = client.get(url + "?event_type=fault_injected").json()["events"]
    assert [e["event_id"] for e in fault] == [run.fault.event_id]
    linked = client.get(url, params={"effect_id": run.effects[0].effect_id}).json()["events"]
    assert linked and all(e["effect_id"] == run.effects[0].effect_id for e in linked)
    assert client.get(url + "?operation=absent").json()["total"] == 0


@pytest.mark.parametrize(("variant", "count"), [("unsafe", 2), ("protected", 1)])
def test_effects(client, tmp_path, variant, count):
    run = run_refund_experiment(variant)
    write_report(run, tmp_path)
    url = f"/runs/{run.run_id}/effects"
    first = run.effects[0]
    evidence = client.get(url, params={"kind": first.kind, "resource_id": first.resource_id}).json()
    assert evidence["total"] == count
    assert len(evidence["effects"]) == count
    assert client.get(url + "?operation_id=absent").json()["total"] == 0


def test_serve(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from chaosgym.cli import app

    run = run_refund_experiment("protected")
    write_report(run, tmp_path)
    (tmp_path / "history.sqlite3").unlink()
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda api, **kwargs: calls.append((api, kwargs)))
    runner = CliRunner()
    args = ["serve", "--root", str(tmp_path), "--port"]
    assert runner.invoke(app, args + ["65536"]).exit_code == 2
    assert runner.invoke(app, args + ["9876"]).exit_code == 0
    api, options = calls[0]
    assert options == dict(host="127.0.0.1", port=9876, proxy_headers=False, access_log=False)
    with TestClient(api, base_url="http://localhost") as client:
        assert client.get("/runs").json()["runs"][0]["run_id"] == run.run_id


def test_compare_endpoint(client, tmp_path):
    from dataclasses import replace

    unsafe = run_refund_experiment("unsafe")
    protected = run_refund_experiment("protected")
    other = replace(run_refund_experiment("protected"), project="other")
    for run in (unsafe, protected, other):
        write_report(run, tmp_path)
    url = f"/compare?before={unsafe.run_id}&after="
    response = client.get(url + protected.run_id)
    assert response.json()["after"]["status"] == "passed"
    assert client.get(url + other.run_id).status_code == 409
    assert client.get(url + "invalid").status_code == 422
