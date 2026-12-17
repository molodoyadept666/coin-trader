import json
import threading
import time

import httpx
import pytest
from solders.pubkey import Pubkey

from api.jupiter_api import JupiterAPI, JupiterAPIError, Quote
from monitoring.price_monitor import (
    PriceMonitor,
    Thresholds,
    evaluate_thresholds,
)
from monitoring.report import ReportWriter
from monitoring.service import MonitorService
from scripts.monitor import main as monitor_main

SOL = JupiterAPI.SOL_PUBKEY
MINT = str(Pubkey.new_unique())


def make_jupiter(prices: list[float], amount: int = 1_000_000) -> JupiterAPI:
    """Подмена Jupiter: очередь цен как out/in для probe amount."""
    queue = list(prices)

    class Stub(JupiterAPI):
        def __init__(self):
            self.client = httpx.Client()
            self.closed = False

        def get_quote(self, input_mint, output_mint, amount):
            if not queue:
                raise JupiterAPIError("цены закончились")
            price = queue.pop(0)
            return Quote(
                input_mint=Pubkey.from_string(str(input_mint)),
                output_mint=Pubkey.from_string(str(output_mint)),
                in_amount=amount,
                out_amount=int(price * amount),
            )

        def close(self):
            self.closed = True
            self.client.close()

    return Stub()


# --- пороги ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        (1.2, "take"),
        (1.0, None),
        (0.9, "miss"),
        (1.25, "take"),
        (0.85, "miss"),
    ],
)
def test_evaluate_thresholds(price, expected):
    thresholds = Thresholds(entry=1.0, take_pct=20, stop_pct=10)

    assert evaluate_thresholds(price, thresholds) == expected


def test_take_has_priority_when_both_crossed():
    # При take_pct=stop_pct=0 оба порога равны entry — приоритет у take.
    thresholds = Thresholds(entry=1.0, take_pct=0, stop_pct=0)

    assert evaluate_thresholds(1.0, thresholds) == "take"


# --- report ------------------------------------------------------------------


def test_report_writer_appends_jsonl(tmp_path):
    path = tmp_path / "nested" / "monitor.jsonl"
    writer = ReportWriter(path)

    writer.write("start", job_id="a", mint=MINT)
    writer.write("result", job_id="a", outcome="take")

    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    second = json.loads(lines[1])
    assert first["event"] == "start"
    assert first["mint"] == MINT
    assert "ts" in first
    assert second["outcome"] == "take"


# --- PriceMonitor ------------------------------------------------------------


def test_price_monitor_take(tmp_path):
    sleeps = []
    monitor = PriceMonitor(
        job_id="job1",
        mint=MINT,
        take_pct=20,
        stop_pct=10,
        jupiter=make_jupiter([1.0, 1.1, 1.25]),
        report=ReportWriter(tmp_path / "r.jsonl"),
        interval_sec=0.01,
        sleep=sleeps.append,
    )

    outcome = monitor.run()

    assert outcome == "take"
    assert monitor.state.value == "take"
    assert monitor.current_price == pytest.approx(1.25)
    assert sleeps == [0.01]
    events = [
        json.loads(line)["event"]
        for line in (tmp_path / "r.jsonl").read_text().splitlines()
    ]
    assert events == ["start", "result"]


def test_price_monitor_miss_with_explicit_entry(tmp_path):
    monitor = PriceMonitor(
        job_id="job2",
        mint=MINT,
        take_pct=20,
        stop_pct=10,
        entry=1.0,
        jupiter=make_jupiter([0.95, 0.89]),
        report=ReportWriter(tmp_path / "r.jsonl"),
        interval_sec=0.01,
        sleep=lambda _: None,
    )

    assert monitor.run() == "miss"
    result = json.loads((tmp_path / "r.jsonl").read_text().splitlines()[-1])
    assert result["outcome"] == "miss"
    assert result["entry"] == 1.0


def test_price_monitor_stop_request(tmp_path):
    monitor = PriceMonitor(
        job_id="job3",
        mint=MINT,
        take_pct=50,
        stop_pct=50,
        entry=1.0,
        jupiter=make_jupiter([1.0] * 10),
        report=ReportWriter(tmp_path / "r.jsonl"),
        interval_sec=0.01,
        sleep=lambda _: monitor.request_stop(),
    )

    assert monitor.run() is None
    assert monitor.state.value == "stopped"


# --- MonitorService ----------------------------------------------------------


def test_monitor_service_blocking_take(tmp_path):
    service = MonitorService(
        jupiter=make_jupiter([1.0, 1.3]),
        report_path=tmp_path / "svc.jsonl",
    )

    snapshot = service.start(
        MINT, take_pct=20, stop_pct=10, entry=1.0, interval_sec=0.01, blocking=True
    )
    service.close()

    assert snapshot["outcome"] == "take"
    assert snapshot["state"] == "take"


def test_monitor_service_background_job(tmp_path):
    prices = [1.0]
    ready = threading.Event()

    class SlowJupiter(JupiterAPI):
        def __init__(self):
            self.client = httpx.Client()

        def get_quote(self, input_mint, output_mint, amount):
            ready.set()
            time.sleep(0.05)
            price = prices[0]
            return Quote(
                input_mint=Pubkey.from_string(str(input_mint)),
                output_mint=Pubkey.from_string(SOL),
                in_amount=amount,
                out_amount=int(price * amount),
            )

        def close(self):
            self.client.close()

    service = MonitorService(
        jupiter=SlowJupiter(),
        report_path=tmp_path / "bg.jsonl",
    )
    started = service.start(
        MINT, take_pct=20, stop_pct=10, entry=1.0, interval_sec=0.05, blocking=False
    )
    assert started["state"] == "running"
    assert ready.wait(1)

    prices[0] = 1.3
    deadline = time.monotonic() + 2
    snapshot = None
    while time.monotonic() < deadline:
        snapshot = service.get(started["job_id"])
        if snapshot and snapshot["outcome"] == "take":
            break
        time.sleep(0.05)

    service.close()
    assert snapshot is not None
    assert snapshot["outcome"] == "take"
    assert any(job["job_id"] == started["job_id"] for job in service.list_jobs())


# --- Jupiter get_quote -------------------------------------------------------


def test_get_quote_request_and_parse():
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "inputMint": MINT,
                "outputMint": SOL,
                "inAmount": "1000000",
                "outAmount": "2500",
            },
        )

    api = JupiterAPI(api_key="k")
    api.client = httpx.Client(
        base_url=JupiterAPI.BASE_URL,
        headers={"x-api-key": "k"},
        transport=httpx.MockTransport(handler),
    )

    quote = api.get_quote(MINT, SOL, 1_000_000)
    api.close()

    assert quote.in_amount == 1_000_000
    assert quote.out_amount == 2500
    assert quote.price == pytest.approx(0.0025)
    assert captured[0].url.path == "/swap/v2/order"
    assert "taker" not in captured[0].url.params


def test_get_quote_error():
    def handler(request):
        return httpx.Response(400, json={"error": "No routes found"})

    api = JupiterAPI(api_key="k")
    api.client = httpx.Client(
        base_url=JupiterAPI.BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(JupiterAPIError, match="400"):
        api.get_quote(MINT, SOL, 1)
    api.close()


# --- CLI ---------------------------------------------------------------------


def test_cli_writes_report_and_prints_result(tmp_path, monkeypatch):
    report = tmp_path / "cli.jsonl"
    fake = make_jupiter([1.0, 1.25])

    monkeypatch.setattr(
        "scripts.monitor.MonitorService",
        lambda report_path: MonitorService(jupiter=fake, report_path=report_path),
    )

    code = monitor_main(
        [
            "--mint",
            MINT,
            "--take",
            "20",
            "--stop",
            "10",
            "--entry",
            "1.0",
            "--interval",
            "0.01",
            "--report",
            str(report),
        ]
    )

    assert code == 0
    lines = report.read_text().strip().splitlines()
    assert json.loads(lines[-1])["outcome"] == "take"
