import asyncio
import os
import time
from typing import Any, NamedTuple, Self

import dotenv
from solana.exceptions import SolanaRpcException
from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Commitment
from solana.rpc.core import RPCException
from solana.rpc.models import TxOpts
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.message import MessageV0, MessageV1
from solders.signature import Signature
from solders.solders import Hash, Instruction, Keypair, Pubkey
from solders.transaction import VersionedTransaction


class ApiError(Exception):
    def __init__(self, status_code: int | None, body: Any) -> None:
        self.status_code = status_code
        self.body = body
        super().__init__(f"{status_code}: {body}")


class TransactionFailedError(Exception):
    def __init__(self, signature: Signature, err: Any) -> None:
        self.signature = signature
        self.err = err
        super().__init__(f"Transaction {signature} failed: {err}")


class LatestBlockhash(NamedTuple):
    blockhash: Hash
    last_valid_block_height: int


class SolanaAPI:
    HELIUS_URL = "https://mainnet.helius-rpc.com/?api-key={key}"
    MIN_INTERVAL_SEC = 1.2
    MAX_RETRIES = 5

    def __init__(self, rpc_url: str | None = None) -> None:
        self.client = AsyncClient(endpoint=rpc_url or self._resolve_rpc_url())
        self._last_request_at = 0.0
        self._throttle_lock = asyncio.Lock()

    @classmethod
    def _resolve_rpc_url(cls) -> str | None:
        dotenv.load_dotenv()
        if rpc_url := os.getenv("RPC_URL"):
            return rpc_url
        if helius_key := os.getenv("HELIUS_API_KEY"):
            return cls.HELIUS_URL.format(key=helius_key)
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    @staticmethod
    def form_message(
            payer: str | Pubkey,
            instructions: list[Instruction],
            blockhash: Hash,
            address_lookup_tables: list[AddressLookupTableAccount] | None = None,
    ) -> MessageV0 | MessageV1:
        payer_key = Pubkey.from_string(str(payer))

        if address_lookup_tables:
            return MessageV0.try_compile(
                payer_key,
                instructions,
                address_lookup_tables,
                blockhash,
            )

        return MessageV1.try_compile(
            payer=payer_key,
            instructions=instructions,
            recent_blockhash=blockhash,
        )

    @staticmethod
    def form_transaction(
            message: MessageV0 | MessageV1,
            signers: list[Keypair]
    ) -> VersionedTransaction:
        return VersionedTransaction(
            message=message,
            keypairs=signers,
        )

    async def get_latest_blockhash(
            self,
            commitment: Commitment | None = None,
    ) -> LatestBlockhash:
        try:
            response = await self.client.get_latest_blockhash(commitment)
        except (SolanaRpcException, RPCException) as exc:
            raise self._to_api_error(exc) from exc

        return LatestBlockhash(
            blockhash=response.value.blockhash,
            last_valid_block_height=response.value.last_valid_block_height,
        )

    async def send_transaction(
            self,
            tx: VersionedTransaction,
            opts: TxOpts | None = None,
    ) -> Signature:
        for attempt in range(self.MAX_RETRIES):
            await self._throttle()
            try:
                response = await self.client.send_transaction(tx, opts)
            except (SolanaRpcException, RPCException) as exc:
                error = self._to_api_error(exc)
                if error.status_code == 429:
                    if attempt < self.MAX_RETRIES - 1:
                        await asyncio.sleep(2 ** attempt)
                    continue
                raise error from exc

            return response.value

        raise ApiError(429, {"message": "rate limited after retries"})

    async def confirm_transaction(
            self,
            signature: Signature,
            last_valid_block_height: int | None = None,
            commitment: Commitment | None = None,
    ) -> None:
        try:
            response = await self.client.confirm_transaction(
                signature,
                commitment=commitment,
                last_valid_block_height=last_valid_block_height,
            )
        except (SolanaRpcException, RPCException) as exc:
            raise self._to_api_error(exc) from exc

        status = response.value[0]
        if status is not None and status.err is not None:
            raise TransactionFailedError(signature, status.err)

    async def _throttle(self) -> None:
        async with self._throttle_lock:
            wait = self.MIN_INTERVAL_SEC - (time.monotonic() - self._last_request_at)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request_at = time.monotonic()

    @staticmethod
    def _to_api_error(exc: Exception) -> ApiError:
        cause = exc.__cause__
        response = getattr(cause, "response", None)
        if response is not None and hasattr(response, "status_code"):
            return ApiError(response.status_code, getattr(response, "text", None))
        if isinstance(exc, RPCException):
            return ApiError(None, exc.args[0] if exc.args else str(exc))
        return ApiError(None, str(cause or exc))

    async def close(self) -> None:
        await self.client.close()
