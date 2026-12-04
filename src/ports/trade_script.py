from typing import Protocol

from solders.solders import Signature


class TradeScript(Protocol):
    def buy_coin(self) -> Signature: ...

    def sell_coin(self) -> Signature: ...