from typing import Protocol

from solders.solders import Signature


class API(Protocol):
    def close(self) -> None: ...
