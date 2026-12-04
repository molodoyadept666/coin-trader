import os
from typing import Self

import dotenv

from solana.rpc.async_api import AsyncClient
from solders.signature import Signature
from solders.transaction import VersionedTransaction
from solders.message import MessageV1
from solders.instruction import Instruction


class SolanaAPI:
    dotenv.load_dotenv()
    RPC_URL = os.getenv("RPC_URL")

    def __init__(self, *args):
        self.client = AsyncClient(endpoint=self.RPC_URL)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def form_instructions(self) -> Instruction:
        ...

    def form_message(self) -> MessageV1:
        ...

    def form_transaction(self) -> VersionedTransaction:
        ...

    def send_transaction(self, tx: VersionedTransaction) -> Signature:
        ...

    def close(self):
        self.client.close()
