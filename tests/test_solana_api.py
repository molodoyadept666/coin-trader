import asyncio
import time
from types import SimpleNamespace

import pytest
from solana.exceptions import SolanaRpcException
from solana.rpc.core import RPCException, TransactionExpiredBlockheightExceededError
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0, MessageV1
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction

import api.solana_api as solana_api
from api.solana_api import (
    ApiError,
    LatestBlockhash,
    SolanaAPI,
    TransactionFailedError,
)


class FakeHTTPStatusError(Exception):
    def __init__(self, status_code: int, text: str = "") -> None:
        super().__init__(f"HTTP {status_code}")
        self.response = SimpleNamespace(status_code=status_code, text=text)


def http_error(status_code: int, text: str = "") -> SolanaRpcException:
    cause = FakeHTTPStatusError(status_code, text)
    exc = SolanaRpcException(cause, lambda: None, None, object())
    exc.__cause__ = cause
    return exc


class FakeClient:
    """Подмена AsyncClient: отвечает заранее заданными результатами по очереди."""

    def __init__(self, send_results=(), confirm_result=None, blockhash_result=None):
        self.send_results = list(send_results)
        self.send_calls = 0
        self.send_opts = []
        self.confirm_result = confirm_result
        self.confirm_kwargs = None
        self.blockhash_result = blockhash_result
        self.closed = False

    async def send_transaction(self, tx, opts=None):
        self.send_calls += 1
        self.send_opts.append(opts)
        result = self.send_results.pop(0)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(value=result)

    async def confirm_transaction(self, signature, **kwargs):
        self.confirm_kwargs = kwargs
        if isinstance(self.confirm_result, Exception):
            raise self.confirm_result
        return self.confirm_result

    async def get_latest_blockhash(self, commitment=None):
        if isinstance(self.blockhash_result, Exception):
            raise self.blockhash_result
        return self.blockhash_result

    async def close(self):
        self.closed = True


@pytest.fixture
def sleeps(monkeypatch):
    """Не ждём реально: запоминаем запрошенные паузы."""
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(solana_api.asyncio, "sleep", fake_sleep)
    return recorded


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(SolanaAPI, "MIN_INTERVAL_SEC", 0)
    return SolanaAPI(rpc_url="http://localhost:8899")


def make_tx() -> VersionedTransaction:
    keypair = Keypair()
    instruction = transfer(
        TransferParams(
            from_pubkey=keypair.pubkey(), to_pubkey=Pubkey.new_unique(), lamports=1
        )
    )
    message = SolanaAPI.form_message(keypair.pubkey(), [instruction], Hash.default())
    return SolanaAPI.form_transaction(message, [keypair])


SIGNATURE = Signature.default()


# --- выбор RPC ---------------------------------------------------------------


@pytest.fixture
def no_dotenv(monkeypatch):
    monkeypatch.setattr(solana_api.dotenv, "load_dotenv", lambda *a, **k: False)
    monkeypatch.delenv("RPC_URL", raising=False)
    monkeypatch.delenv("HELIUS_API_KEY", raising=False)


def test_rpc_url_from_env_has_priority(no_dotenv, monkeypatch):
    monkeypatch.setenv("RPC_URL", "http://custom:8899")
    monkeypatch.setenv("HELIUS_API_KEY", "secret")

    assert SolanaAPI._resolve_rpc_url() == "http://custom:8899"


def test_rpc_url_falls_back_to_helius(no_dotenv, monkeypatch):
    monkeypatch.setenv("HELIUS_API_KEY", "secret")

    assert SolanaAPI._resolve_rpc_url() == (
        "https://mainnet.helius-rpc.com/?api-key=secret"
    )


def test_rpc_url_none_without_config(no_dotenv):
    assert SolanaAPI._resolve_rpc_url() is None


# --- сборка сообщения и транзакции ----------------------------------------------


def test_form_message_without_lookup_tables_is_v1():
    payer = Keypair().pubkey()
    instruction = transfer(
        TransferParams(from_pubkey=payer, to_pubkey=Pubkey.new_unique(), lamports=1)
    )

    message = SolanaAPI.form_message(str(payer), [instruction], Hash.default())

    assert isinstance(message, MessageV1)


def test_form_message_with_lookup_tables_is_v0():
    payer = Keypair().pubkey()
    destination = Pubkey.new_unique()
    instruction = transfer(
        TransferParams(from_pubkey=payer, to_pubkey=destination, lamports=1)
    )
    table = AddressLookupTableAccount(Pubkey.new_unique(), [destination])

    message = SolanaAPI.form_message(payer, [instruction], Hash.default(), [table])

    assert isinstance(message, MessageV0)
    assert len(message.address_table_lookups) == 1


def test_form_transaction_is_signed():
    tx = make_tx()

    assert isinstance(tx, VersionedTransaction)
    assert tx.signatures[0] != Signature.default()


# --- отправка ----------------------------------------------------------------


def test_send_transaction_returns_signature(api):
    api.client = FakeClient(send_results=[SIGNATURE])

    result = asyncio.run(api.send_transaction(make_tx()))

    assert result == SIGNATURE
    assert api.client.send_calls == 1


def test_send_transaction_passes_opts(api):
    api.client = FakeClient(send_results=[SIGNATURE])
    opts = solana_api.TxOpts(skip_preflight=True)

    asyncio.run(api.send_transaction(make_tx(), opts))

    assert api.client.send_opts == [opts]


def test_send_transaction_retries_on_429_with_backoff(api, sleeps):
    api.client = FakeClient(
        send_results=[http_error(429), http_error(429), SIGNATURE]
    )

    result = asyncio.run(api.send_transaction(make_tx()))

    assert result == SIGNATURE
    assert api.client.send_calls == 3
    assert sleeps == [1, 2]


def test_send_transaction_gives_up_after_max_retries(api, sleeps):
    api.client = FakeClient(
        send_results=[http_error(429) for _ in range(SolanaAPI.MAX_RETRIES)]
    )

    with pytest.raises(ApiError) as info:
        asyncio.run(api.send_transaction(make_tx()))

    assert info.value.status_code == 429
    assert api.client.send_calls == SolanaAPI.MAX_RETRIES
    # после последней попытки лишний раз не спим
    assert len(sleeps) == SolanaAPI.MAX_RETRIES - 1


def test_send_transaction_does_not_retry_other_http_errors(api, sleeps):
    api.client = FakeClient(send_results=[http_error(500, "boom"), SIGNATURE])

    with pytest.raises(ApiError) as info:
        asyncio.run(api.send_transaction(make_tx()))

    assert info.value.status_code == 500
    assert info.value.body == "boom"
    assert api.client.send_calls == 1


def test_send_transaction_wraps_rpc_errors(api):
    api.client = FakeClient(send_results=[RPCException("preflight failed")])

    with pytest.raises(ApiError) as info:
        asyncio.run(api.send_transaction(make_tx()))

    assert info.value.status_code is None
    assert info.value.body == "preflight failed"


def test_send_transaction_wraps_network_errors(api):
    cause = ConnectionError("connection reset")
    exc = SolanaRpcException(cause, lambda: None, None, object())
    exc.__cause__ = cause
    api.client = FakeClient(send_results=[exc])

    with pytest.raises(ApiError) as info:
        asyncio.run(api.send_transaction(make_tx()))

    assert info.value.status_code is None
    assert "connection reset" in info.value.body


def test_send_transaction_throttles_between_requests(monkeypatch):
    monkeypatch.setattr(SolanaAPI, "MIN_INTERVAL_SEC", 0.1)
    api = SolanaAPI(rpc_url="http://localhost:8899")
    api.client = FakeClient(send_results=[SIGNATURE, SIGNATURE])
    tx = make_tx()

    async def run():
        await api.send_transaction(tx)
        started = time.monotonic()
        await api.send_transaction(tx)
        return time.monotonic() - started

    assert asyncio.run(run()) >= 0.09


def test_concurrent_sends_are_spaced(monkeypatch):
    monkeypatch.setattr(SolanaAPI, "MIN_INTERVAL_SEC", 0.1)
    api = SolanaAPI(rpc_url="http://localhost:8899")
    api.client = FakeClient(send_results=[SIGNATURE] * 3)
    tx = make_tx()

    async def run():
        started = time.monotonic()
        await asyncio.gather(*(api.send_transaction(tx) for _ in range(3)))
        return time.monotonic() - started

    # три отправки подряд: две паузы по 0.1 с
    assert asyncio.run(run()) >= 0.18


# --- blockhash и подтверждение -----------------------------------------------------


def test_get_latest_blockhash(api):
    blockhash = Hash.new_unique()
    api.client = FakeClient(
        blockhash_result=SimpleNamespace(
            value=SimpleNamespace(blockhash=blockhash, last_valid_block_height=42)
        )
    )

    result = asyncio.run(api.get_latest_blockhash())

    assert result == LatestBlockhash(blockhash, 42)


def test_get_latest_blockhash_wraps_errors(api):
    api.client = FakeClient(blockhash_result=http_error(503, "down"))

    with pytest.raises(ApiError) as info:
        asyncio.run(api.get_latest_blockhash())

    assert info.value.status_code == 503


def test_confirm_transaction_success(api):
    api.client = FakeClient(
        confirm_result=SimpleNamespace(value=[SimpleNamespace(err=None)])
    )

    asyncio.run(api.confirm_transaction(SIGNATURE, last_valid_block_height=100))

    assert api.client.confirm_kwargs == {
        "commitment": None,
        "last_valid_block_height": 100,
    }


def test_confirm_transaction_failed_on_chain(api):
    api.client = FakeClient(
        confirm_result=SimpleNamespace(value=[SimpleNamespace(err="InstructionError")])
    )

    with pytest.raises(TransactionFailedError) as info:
        asyncio.run(api.confirm_transaction(SIGNATURE))

    assert info.value.signature == SIGNATURE
    assert info.value.err == "InstructionError"


def test_confirm_transaction_propagates_expiry(api):
    api.client = FakeClient(
        confirm_result=TransactionExpiredBlockheightExceededError("expired")
    )

    with pytest.raises(TransactionExpiredBlockheightExceededError):
        asyncio.run(api.confirm_transaction(SIGNATURE, last_valid_block_height=1))


# --- закрытие ----------------------------------------------------------------------


def test_async_context_manager_closes_client(monkeypatch):
    monkeypatch.setattr(SolanaAPI, "MIN_INTERVAL_SEC", 0)

    async def run():
        async with SolanaAPI(rpc_url="http://localhost:8899") as api:
            api.client = FakeClient()
            return api.client

    client = asyncio.run(run())

    assert client.closed
