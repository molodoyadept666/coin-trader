from pathlib import Path
import threading
import uuid

from api.jupiter_api import JupiterAPI
from monitoring.price_monitor import (
    DEFAULT_INTERVAL_SEC,
    DEFAULT_PROBE_AMOUNT,
    PriceMonitor,
)
from monitoring.report import ReportWriter

DEFAULT_REPORT_PATH = Path("reports/monitor.jsonl")


class MonitorService:
    """Реестр фоновых мониторов: один поток на job."""

    def __init__(
            self,
            jupiter: JupiterAPI | None = None,
            report_path: str | Path = DEFAULT_REPORT_PATH,
    ) -> None:
        self._owns_jupiter = jupiter is None
        self.jupiter = jupiter or JupiterAPI()
        self.report_path = Path(report_path)
        self.report = ReportWriter(self.report_path)
        self._lock = threading.Lock()
        self._jobs: dict[str, PriceMonitor] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._closed = False

    def start(
            self,
            mint: str,
            take_pct: float,
            stop_pct: float,
            *,
            entry: float | None = None,
            interval_sec: float = DEFAULT_INTERVAL_SEC,
            probe_amount: int = DEFAULT_PROBE_AMOUNT,
            report_path: str | Path | None = None,
            blocking: bool = False,
    ) -> dict:
        if self._closed:
            raise RuntimeError("MonitorService закрыт")

        job_id = uuid.uuid4().hex[:12]
        report = (
            ReportWriter(report_path) if report_path is not None else self.report
        )
        monitor = PriceMonitor(
            job_id=job_id,
            mint=mint,
            take_pct=take_pct,
            stop_pct=stop_pct,
            jupiter=self.jupiter,
            report=report,
            entry=entry,
            interval_sec=interval_sec,
            probe_amount=probe_amount,
        )

        with self._lock:
            self._jobs[job_id] = monitor

        if blocking:
            monitor.run()
            return monitor.snapshot()

        thread = threading.Thread(
            target=self._run_job,
            args=(job_id, monitor),
            name=f"monitor-{job_id}",
            daemon=True,
        )
        with self._lock:
            self._threads[job_id] = thread
        thread.start()
        return monitor.snapshot()

    def _run_job(self, job_id: str, monitor: PriceMonitor) -> None:
        try:
            monitor.run()
        except Exception:
            pass  # ошибка уже записана в monitor.snapshot / report
        finally:
            with self._lock:
                self._threads.pop(job_id, None)

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            monitor = self._jobs.get(job_id)
        return None if monitor is None else monitor.snapshot()

    def list_jobs(self) -> list[dict]:
        with self._lock:
            monitors = list(self._jobs.values())
        return [monitor.snapshot() for monitor in monitors]

    def stop(self, job_id: str) -> dict | None:
        with self._lock:
            monitor = self._jobs.get(job_id)
            thread = self._threads.get(job_id)
        if monitor is None:
            return None
        monitor.request_stop()
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        return monitor.snapshot()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        with self._lock:
            monitors = list(self._jobs.values())
            threads = list(self._threads.values())

        for monitor in monitors:
            monitor.request_stop()
        for thread in threads:
            thread.join(timeout=5)

        if self._owns_jupiter:
            self.jupiter.close()
