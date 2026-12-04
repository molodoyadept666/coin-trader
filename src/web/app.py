import atexit
from pathlib import Path

from flask import Flask, jsonify, send_from_directory

from scripts.trade_scripts.solana_trade_script import SolanaTradeScript

STATIC_DIR = Path(__file__).parent / "static"


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")

    trade = SolanaTradeScript()
    atexit.register(trade.close)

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

    return app
