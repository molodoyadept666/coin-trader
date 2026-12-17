import pytest
from solders.signature import Signature

import web.app
from web.app import create_app


class FakeTradeScript:
    instances = 0

    def __init__(self, *args):
        FakeTradeScript.instances += 1
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def buy_token(self) -> Signature:
        return Signature.default()

    def sell_token(self) -> Signature:
        return Signature.default()


class FakeMonitorService:
    def __init__(self):
        self.closed = False
        self.started = []
        self.jobs = {}

    def start(self, mint, take_pct, stop_pct, **kwargs):
        job_id = f"job-{len(self.jobs) + 1}"
        snapshot = {
            "job_id": job_id,
            "mint": mint,
            "state": "running",
            "outcome": None,
            "entry": kwargs.get("entry"),
            "take_pct": take_pct,
            "stop_pct": stop_pct,
            "take_price": None,
            "stop_price": None,
            "current_price": None,
            "interval_sec": kwargs.get("interval_sec"),
            "error": None,
            "elapsed_sec": 0,
        }
        self.started.append((mint, take_pct, stop_pct, kwargs))
        self.jobs[job_id] = snapshot
        return snapshot

    def get(self, job_id):
        return self.jobs.get(job_id)

    def list_jobs(self):
        return list(self.jobs.values())

    def stop(self, job_id):
        snapshot = self.jobs.get(job_id)
        if snapshot is None:
            return None
        snapshot = {**snapshot, "state": "stopped"}
        self.jobs[job_id] = snapshot
        return snapshot

    def close(self):
        self.closed = True


@pytest.fixture
def monitors():
    return FakeMonitorService()


@pytest.fixture
def client(monitors):
    FakeTradeScript.instances = 0
    app = create_app(trade=FakeTradeScript(), monitors=monitors)
    app.config["TESTING"] = True
    return app.test_client()


def test_index_served(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"coin-trader" in response.data


@pytest.mark.parametrize("path", ["/static/app.js", "/static/style.css"])
def test_static_files_served(client, path):
    assert client.get(path).status_code == 200


def test_status(client):
    response = client.get("/api/status")

    assert response.status_code == 200
    assert response.get_json() == {"ok": True}


@pytest.mark.parametrize("action", ["buy", "sell"])
def test_trade_returns_signature(client, action):
    response = client.post(f"/api/{action}")

    assert response.status_code == 200
    assert response.get_json() == {
        "action": action,
        "signature": str(Signature.default()),
    }


@pytest.mark.parametrize("action", ["buy", "sell"])
def test_trade_requires_post(client, action):
    assert client.get(f"/api/{action}").status_code == 405


def test_trade_script_created_once(client):
    for _ in range(3):
        client.post("/api/buy")
        client.post("/api/sell")

    assert FakeTradeScript.instances == 1


def test_close_hooks_registered_at_exit(monkeypatch, monitors):
    registered = []
    monkeypatch.setattr(web.app.atexit, "register", registered.append)

    create_app(trade=FakeTradeScript(), monitors=monitors)

    assert [fn.__name__ for fn in registered] == ["close", "close"]
    assert registered[0].__self__.__class__ is FakeTradeScript
    assert registered[1].__self__ is monitors


def test_start_monitor(client, monitors):
    response = client.post(
        "/api/monitor",
        json={"mint": "Mint111", "take": 20, "stop": 10, "entry": 1.0, "interval": 1},
    )

    assert response.status_code == 201
    body = response.get_json()
    assert body["ok"] is True
    assert body["job_id"] == "job-1"
    assert body["mint"] == "Mint111"
    assert monitors.started[0][0] == "Mint111"
    assert monitors.started[0][1] == 20
    assert monitors.started[0][2] == 10


def test_start_monitor_requires_fields(client):
    response = client.post("/api/monitor", json={"take": 20, "stop": 10})

    assert response.status_code == 400
    assert response.get_json()["ok"] is False


def test_monitor_status_and_list(client, monitors):
    created = client.post(
        "/api/monitor", json={"mint": "Mint111", "take": 20, "stop": 10}
    ).get_json()
    job_id = created["job_id"]

    status = client.get(f"/api/monitor/{job_id}")
    assert status.status_code == 200
    assert status.get_json()["job_id"] == job_id

    listed = client.get("/api/monitors")
    assert listed.status_code == 200
    assert len(listed.get_json()["jobs"]) == 1


def test_stop_monitor(client, monitors):
    created = client.post(
        "/api/monitor", json={"mint": "Mint111", "take": 20, "stop": 10}
    ).get_json()

    response = client.post(f"/api/monitor/{created['job_id']}/stop")

    assert response.status_code == 200
    assert response.get_json()["state"] == "stopped"


def test_monitor_not_found(client):
    assert client.get("/api/monitor/missing").status_code == 404
    assert client.post("/api/monitor/missing/stop").status_code == 404
