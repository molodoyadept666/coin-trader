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


@pytest.fixture
def client(monkeypatch):
    FakeTradeScript.instances = 0
    monkeypatch.setattr(web.app, "SolanaTradeScript", FakeTradeScript)
    app = create_app()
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


def test_trade_script_close_registered_at_exit(monkeypatch):
    registered = []
    monkeypatch.setattr(web.app, "SolanaTradeScript", FakeTradeScript)
    monkeypatch.setattr(web.app.atexit, "register", registered.append)

    create_app()

    assert len(registered) == 1
    assert registered[0].__self__.__class__ is FakeTradeScript
    assert registered[0].__name__ == "close"
