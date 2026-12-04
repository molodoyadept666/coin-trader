from solders.solders import Signature

from api.jupiter_api import JupiterAPI
from api.solana_api import SolanaAPI
from utils.async_runner import AsyncRunner


class SolanaTradeScript:
    def __init__(self):
        self._closed = False
        self.runner = AsyncRunner("solana-runner")
        self.solana_api = SolanaAPI()
        self.jupiter_api = JupiterAPI()

    def buy_token(self) -> Signature:
        return Signature()

    def sell_token(self) -> Signature:
        return Signature()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        try:
            self.runner.run(
                self.solana_api.close(), timeout=self.runner.SHUTDOWN_TIMEOUT_SEC
            )
        finally:
            self.jupiter_api.close()
            self.runner.close()
