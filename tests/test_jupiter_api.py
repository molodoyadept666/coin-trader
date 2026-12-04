import base64

import httpx
import pytest
from solders.hash import Hash
from solders.message import MessageV0
from solders.pubkey import Pubkey

from api.jupiter_api import JupiterAPI, JupiterAPIError, TransactionInstructions

SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
TAKER = str(Pubkey.new_unique())
PROGRAM = str(Pubkey.new_unique())
ALT_KEY = str(Pubkey.new_unique())
ALT_ADDRESSES = [str(Pubkey.new_unique()) for _ in range(3)]


def make_instruction(data: bytes = b"\x01\x02") -> dict:
    return {
        "programId": PROGRAM,
        "accounts": [
            {"pubkey": TAKER, "isSigner": True, "isWritable": True},
            {"pubkey": str(Pubkey.new_unique()), "isSigner": False, "isWritable": False},
        ],
        "data": base64.b64encode(data).decode(),
    }


def make_build_response(**overrides) -> dict:
    body = {
        "inputMint": SOL,
        "outputMint": USDC,
        "inAmount": "1000000000",
        "outAmount": "150000000",
        "otherAmountThreshold": "149250000",
        "swapMode": "ExactIn",
        "slippageBps": 50,
        "priceImpactPct": "0.001",
        "routePlan": [],
        "computeBudgetInstructions": [make_instruction(b"\x03")],
        "setupInstructions": [make_instruction(b"\x04")],
        "swapInstruction": make_instruction(b"\x05"),
        "cleanupInstruction": make_instruction(b"\x06"),
        "otherInstructions": [make_instruction(b"\x07")],
        "tipInstruction": None,
        "addressesByLookupTableAddress": {ALT_KEY: ALT_ADDRESSES},
        "transactionVersion": 0,
        "blockhashWithMetadata": {
            "blockhash": list(bytes(range(32))),
            "lastValidBlockHeight": 123456,
            "fetchedAt": {"secs_since_epoch": 1, "nanos_since_epoch": 2},
        },
    }
    body.update(overrides)
    return body


def make_api(handler, api_key="test-key") -> JupiterAPI:
    api = JupiterAPI(api_key=api_key)
    api.client = httpx.Client(
        base_url=JupiterAPI.BASE_URL,
        headers={"x-api-key": api_key} if api_key else {},
        transport=httpx.MockTransport(handler),
    )
    return api


def ok_handler(body=None, captured=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured.append(request)
        return httpx.Response(200, json=body if body is not None else make_build_response())

    return handler


def test_request_url_params_and_api_key():
    captured: list[httpx.Request] = []
    api = make_api(ok_handler(captured=captured))

    api.get_transaction_instructions(
        USDC, 1_000_000_000, TAKER, input_mint=SOL, slippage_bps=100
    )

    request = captured[0]
    assert request.method == "GET"
    assert request.url.path == "/swap/v2/build"
    assert request.headers["x-api-key"] == "test-key"
    assert dict(request.url.params) == {
        "inputMint": SOL,
        "outputMint": USDC,
        "amount": "1000000000",
        "taker": TAKER,
        "slippageBps": "100",
    }


def test_input_mint_defaults_to_sol():
    captured: list[httpx.Request] = []
    api = make_api(ok_handler(captured=captured))

    api.get_transaction_instructions(USDC, 1, TAKER)

    assert captured[0].url.params["inputMint"] == SOL


def test_optional_params_are_sent_only_when_set():
    captured: list[httpx.Request] = []
    api = make_api(ok_handler(captured=captured))

    api.get_transaction_instructions(
        USDC,
        1,
        TAKER,
        input_mint=SOL,
        compute_unit_price_percentile="veryHigh",
        fast=True,
    )

    params = dict(captured[0].url.params)
    assert params["computeUnitPricePercentile"] == "veryHigh"
    assert params["mode"] == "fast"


def test_accepts_pubkey_objects():
    captured: list[httpx.Request] = []
    api = make_api(ok_handler(captured=captured))

    api.get_transaction_instructions(
        Pubkey.from_string(USDC),
        1,
        Pubkey.from_string(TAKER),
        input_mint=Pubkey.from_string(SOL),
    )

    params = dict(captured[0].url.params)
    assert params["inputMint"] == SOL
    assert params["taker"] == TAKER


def test_parses_quote_fields():
    params = make_api(ok_handler()).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)

    assert isinstance(params, TransactionInstructions)
    assert params.input_mint == Pubkey.from_string(SOL)
    assert params.output_mint == Pubkey.from_string(USDC)
    assert params.in_amount == 1_000_000_000
    assert params.out_amount == 150_000_000
    assert params.other_amount_threshold == 149_250_000
    assert params.slippage_bps == 50
    assert params.price_impact_pct == pytest.approx(0.001)


def test_parses_instructions():
    params = make_api(ok_handler()).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)

    swap = params.swap_instruction
    assert swap.program_id == Pubkey.from_string(PROGRAM)
    assert swap.data == b"\x05"
    assert swap.accounts[0].pubkey == Pubkey.from_string(TAKER)
    assert swap.accounts[0].is_signer is True
    assert swap.accounts[0].is_writable is True
    assert swap.accounts[1].is_signer is False
    assert swap.accounts[1].is_writable is False

    assert [i.data for i in params.compute_budget_instructions] == [b"\x03"]
    assert [i.data for i in params.setup_instructions] == [b"\x04"]
    assert [i.data for i in params.other_instructions] == [b"\x07"]
    assert params.cleanup_instruction is not None
    assert params.tip_instruction is None


def test_instructions_order():
    tip = make_instruction(b"\x08")
    api = make_api(ok_handler(make_build_response(tipInstruction=tip)))
    params = api.get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)

    # compute budget, setup, swap, cleanup, other, tip
    assert [i.data for i in params.instructions] == [
        b"\x03", b"\x04", b"\x05", b"\x06", b"\x07", b"\x08",
    ]


def test_missing_optional_instructions():
    body = make_build_response(
        computeBudgetInstructions=[],
        setupInstructions=[],
        cleanupInstruction=None,
        otherInstructions=[],
    )
    params = make_api(ok_handler(body)).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)

    assert params.cleanup_instruction is None
    assert [i.data for i in params.instructions] == [b"\x05"]


def test_parses_lookup_tables_and_blockhash():
    params = make_api(ok_handler()).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)

    assert len(params.address_lookup_tables) == 1
    table = params.address_lookup_tables[0]
    assert table.key == Pubkey.from_string(ALT_KEY)
    assert table.addresses == [Pubkey.from_string(a) for a in ALT_ADDRESSES]
    assert params.recent_blockhash == Hash.from_bytes(bytes(range(32)))
    assert params.last_valid_block_height == 123456


def test_null_lookup_tables():
    body = make_build_response(addressesByLookupTableAddress=None)
    params = make_api(ok_handler(body)).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)

    assert params.address_lookup_tables == []


def test_params_compile_into_v0_message():
    taker = Pubkey.new_unique()
    body = make_build_response(
        swapInstruction={
            "programId": PROGRAM,
            "accounts": [
                {"pubkey": str(taker), "isSigner": True, "isWritable": True}
            ],
            "data": base64.b64encode(b"\x05").decode(),
        },
        computeBudgetInstructions=[],
        setupInstructions=[],
        cleanupInstruction=None,
        otherInstructions=[],
    )
    params = make_api(ok_handler(body)).get_transaction_instructions(
        USDC, 1, str(taker), input_mint=SOL
    )

    message = MessageV0.try_compile(
        taker, params.instructions, params.address_lookup_tables, params.recent_blockhash
    )

    assert message.recent_blockhash == params.recent_blockhash


def test_api_error_message_is_raised():
    def handler(request):
        return httpx.Response(400, json={"error": "No routes found"})

    with pytest.raises(JupiterAPIError, match="400.*No routes found"):
        make_api(handler).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)


def test_non_json_error_is_raised():
    def handler(request):
        return httpx.Response(502, text="Bad Gateway")

    with pytest.raises(JupiterAPIError, match="502"):
        make_api(handler).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)


def test_malformed_response_is_raised():
    body = make_build_response()
    del body["swapInstruction"]

    with pytest.raises(JupiterAPIError, match="формат"):
        make_api(ok_handler(body)).get_transaction_instructions(USDC, 1, TAKER, input_mint=SOL)


def test_api_key_is_read_from_env(monkeypatch):
    monkeypatch.setenv("JUPITER_API_KEY", "env-key")

    api = JupiterAPI()

    assert api.client.headers["x-api-key"] == "env-key"
    api.close()


def test_no_api_key_header_when_not_configured(monkeypatch):
    monkeypatch.delenv("JUPITER_API_KEY", raising=False)
    monkeypatch.setattr("api.jupiter_api.dotenv.load_dotenv", lambda *a, **k: False)

    api = JupiterAPI()

    assert "x-api-key" not in api.client.headers
    api.close()


def test_context_manager_closes_client():
    with JupiterAPI(api_key="k") as api:
        client = api.client

    assert client.is_closed
