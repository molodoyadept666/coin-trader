import atexit
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from monitoring.price_monitor import DEFAULT_INTERVAL_SEC, DEFAULT_PROBE_AMOUNT
from monitoring.service import DEFAULT_REPORT_PATH, MonitorService
from scripts.trade_scripts.solana_trade_script import SolanaTradeScript

STATIC_DIR = Path(__file__).parent / "static"


def create_app(
        trade: SolanaTradeScript | None = None,
        monitors: MonitorService | None = None,
) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")

    trade = trade or SolanaTradeScript()
    monitors = monitors or MonitorService()
    # У Flask нет хука остановки сервера, поэтому закрываем ядро при выходе из процесса.
    atexit.register(trade.close)
    atexit.register(monitors.close)

    @app.get("/")
    def index():
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/api/status")
    def status():
        return jsonify(ok=True)

    @app.post("/api/buy")
    def buy():
        signature = trade.buy_token()
        return jsonify(action="buy", signature=str(signature))

    @app.post("/api/sell")
    def sell():
        signature = trade.sell_token()
        return jsonify(action="sell", signature=str(signature))

    @app.post("/api/monitor")
    def start_monitor():
        payload = request.get_json(silent=True) or {}
        data = {**request.args.to_dict(), **payload}

        mint = data.get("mint")
        if not mint:
            return jsonify(ok=False, error="mint обязателен"), 400

        try:
            take_pct = float(data["take"])
            stop_pct = float(data["stop"])
        except (KeyError, TypeError, ValueError):
            return jsonify(ok=False, error="take и stop обязательны и должны быть числами"), 400

        entry = data.get("entry")
        interval = data.get("interval_sec", data.get("interval", DEFAULT_INTERVAL_SEC))
        probe_amount = data.get("probe_amount", DEFAULT_PROBE_AMOUNT)
        report_path = data.get("report_path", data.get("report"))

        try:
            snapshot = monitors.start(
                mint=str(mint),
                take_pct=take_pct,
                stop_pct=stop_pct,
                entry=float(entry) if entry is not None else None,
                interval_sec=float(interval),
                probe_amount=int(probe_amount),
                report_path=report_path or DEFAULT_REPORT_PATH,
                blocking=False,
            )
        except (TypeError, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400

        return jsonify(ok=True, **snapshot), 201

    @app.get("/api/monitor/<job_id>")
    def monitor_status(job_id: str):
        snapshot = monitors.get(job_id)
        if snapshot is None:
            return jsonify(ok=False, error="job не найден"), 404
        return jsonify(ok=True, **snapshot)

    @app.get("/api/monitors")
    def list_monitors():
        return jsonify(ok=True, jobs=monitors.list_jobs())

    @app.post("/api/monitor/<job_id>/stop")
    def stop_monitor(job_id: str):
        snapshot = monitors.stop(job_id)
        if snapshot is None:
            return jsonify(ok=False, error="job не найден"), 404
        return jsonify(ok=True, **snapshot)

    return app
