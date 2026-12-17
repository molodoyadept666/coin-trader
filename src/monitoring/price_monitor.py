from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
import time
from typing import Literal

from api.jupiter_api import JupiterAPI
from monitoring.report import ReportWriter

Outcome = Literal["take", "miss"]


class MonitorState(str, Enum):
    RUNNING = "running"
    TAKE = "take"
    MISS = "miss"
    STOPPED = "stopped"
    ERROR = "error"


@dataclass(frozen=True)
class Thresholds:
    entry: float
    take_pct: float
    stop_pct: float

    @property
    def take_price(self) -> float:
        return self.entry * (1 + self.take_pct / 100)

    @property
    def stop_price(self) -> float:
        return self.entry * (1 - self.stop_pct / 100)


def evaluate_thresholds(price: float, thresholds: Thresholds) -> Outcome | None:
    """Сравнить цену с take/stop. При одновременном пересечении приоритет у take."""
    if price >= thresholds.take_price:
        return "take"
    if price <= thresholds.stop_price:
        return "miss"
    return None


DEFAULT_PROBE_AMOUNT = 1_000_000  # raw units токена; для % масштаб не важен
DEFAULT_INTERVAL_SEC = 5.0


class PriceMonitor:
    """Опрос цены token→SOL до take/miss. Реальных продаж нет."""

    def __init__(
            self,
            *,
            job_id: str,
            mint: str,
            take_pct: float,
            stop_pct: float,
            jupiter: JupiterAPI,
            report: ReportWriter,
            entry: float | None = None,
            interval_sec: float = DEFAULT_INTERVAL_SEC,
            probe_amount: int = DEFAULT_PROBE_AMOUNT,
            sleep: Callable[[float], None] = time.sleep,
            now: Callable[[], float] = time.monotonic,
    ) -> None:
        if take_pct < 0 or stop_pct < 0:
            raise ValueError("take_pct и stop_pct должны быть >= 0")
        if interval_sec <= 0:
            raise ValueError("interval_sec должен быть > 0")
        if probe_amount <= 0:
            raise ValueError("probe_amount должен быть > 0")

        self.job_id = job_id
        self.mint = mint
        self.take_pct = take_pct
        self.stop_pct = stop_pct
        self.jupiter = jupiter
        self.report = report
        self.interval_sec = interval_sec
        self.probe_amount = probe_amount
        self._sleep = sleep
        self._now = now

        self._stop_requested = False
        self.state = MonitorState.RUNNING
        self.entry = entry
        self.current_price: float | None = None
        self.outcome: Outcome | None = None
        self.error: str | None = None
        self.started_at = self._now()
        self.finished_at: float | None = None
        self.thresholds: Thresholds | None = None

    def request_stop(self) -> None:
        self._stop_requested = True

    def fetch_price(self) -> float:
        quote = self.jupiter.get_quote(
            input_mint=self.mint,
            output_mint=JupiterAPI.SOL_PUBKEY,
            amount=self.probe_amount,
        )
        return quote.price

    def run(self) -> Outcome | None:
        try:
            if self.entry is None:
                self.entry = self.fetch_price()

            self.thresholds = Thresholds(
                entry=self.entry,
                take_pct=self.take_pct,
                stop_pct=self.stop_pct,
            )
            self.report.write(
                "start",
                job_id=self.job_id,
                mint=self.mint,
                entry=self.entry,
                take_pct=self.take_pct,
                stop_pct=self.stop_pct,
                take_price=self.thresholds.take_price,
                stop_price=self.thresholds.stop_price,
                interval_sec=self.interval_sec,
            )

            while not self._stop_requested:
                self.current_price = self.fetch_price()
                outcome = evaluate_thresholds(self.current_price, self.thresholds)
                if outcome is not None:
                    self._finish(outcome)
                    return outcome
                self._sleep(self.interval_sec)

            self.state = MonitorState.STOPPED
            self.finished_at = self._now()
            return None
        except Exception as exc:
            self.state = MonitorState.ERROR
            self.error = str(exc)
            self.finished_at = self._now()
            self.report.write(
                "error",
                job_id=self.job_id,
                mint=self.mint,
                error=self.error,
            )
            raise

    def _finish(self, outcome: Outcome) -> None:
        self.outcome = outcome
        self.state = MonitorState.TAKE if outcome == "take" else MonitorState.MISS
        self.finished_at = self._now()
        self.report.write(
            "result",
            job_id=self.job_id,
            mint=self.mint,
            outcome=outcome,
            price=self.current_price,
            entry=self.entry,
            take_pct=self.take_pct,
            stop_pct=self.stop_pct,
            elapsed_sec=self.finished_at - self.started_at,
        )

    def snapshot(self) -> dict:
        return {
            "job_id": self.job_id,
            "mint": self.mint,
            "state": self.state.value,
            "outcome": self.outcome,
            "entry": self.entry,
            "take_pct": self.take_pct,
            "stop_pct": self.stop_pct,
            "take_price": self.thresholds.take_price if self.thresholds else None,
            "stop_price": self.thresholds.stop_price if self.thresholds else None,
            "current_price": self.current_price,
            "interval_sec": self.interval_sec,
            "error": self.error,
            "elapsed_sec": (self.finished_at or self._now()) - self.started_at,
        }
