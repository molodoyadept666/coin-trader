from solders.solders import Signature
from api.solana_api import SolanaAPI

class SolanaTradeScript:
    def __init__(self, *args):
        self.api = SolanaAPI(*args)

    def buy_token(self) -> Signature:
        return Signature()

    def sell_token(self) -> Signature:
        return Signature()