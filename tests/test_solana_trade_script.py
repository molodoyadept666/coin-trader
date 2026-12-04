import threading

import pytest
from solders.signature import Signature

import api.solana_api as solana_api
from scripts.trade_scripts.solana_trade_script import SolanaTradeScript


class FakeSolanaClient:
    def __init__(self):
        self.closed_in_thread = None

    async def close(self):
        self.closed_in_thread = threading.current_thread().name


@pytest.fixture
def script(monkeypatch):
    monkeypatch.setattr(solana_api.dotenv, "load_dotenv", lambda *a, **k: False)
    trade = SolanaTradeScript()
    trade.solana_api.client = FakeSolanaClient()
    yield trade
    trade.close()


def test_async_api_is_called_through_runner(script):
    async def send_stub():
        return threading.current_thread().name, Signature.default()

    thread_name, signature = script.runner.run(send_stub())

    assert thread_name == "solana-runner"
    assert signature == Signature.default()


def test_close_closes_clients_and_stops_runner(script):
    client = script.solana_api.client
    runner_thread = script.runner._thread

    script.close()

    # async-клиент закрывается на фоновом loop, где он и работал
    assert client.closed_in_thread == "solana-runner"
    assert script.jupiter_api.client.is_closed
    assert not runner_thread.is_alive()


def test_close_is_idempotent(script):
    script.close()
    script.close()
