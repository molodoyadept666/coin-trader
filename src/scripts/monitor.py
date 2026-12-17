"""CLI: мониторинг mint по take/stop (%) до результата take|miss."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from monitoring.price_monitor import DEFAULT_INTERVAL_SEC, DEFAULT_PROBE_AMOUNT
from monitoring.service import DEFAULT_REPORT_PATH, MonitorService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Фоновый монитор цены token→SOL. "
            "take/stop — проценты от входной цены. Отчёт пишется в JSONL."
        )
    )
    parser.add_argument("--mint", required=True, help="Mint токена")
    parser.add_argument(
        "--take",
        type=float,
        required=True,
        help="Take-profit в процентах роста от entry (например 20)",
    )
    parser.add_argument(
        "--stop",
        type=float,
        required=True,
        help="Stop-loss в процентах падения от entry (например 10)",
    )
    parser.add_argument(
        "--entry",
        type=float,
        default=None,
        help="Входная цена (out/in). Если не задана — берётся первая котировка",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SEC,
        help=f"Интервал опроса в секундах (по умолчанию {DEFAULT_INTERVAL_SEC})",
    )
    parser.add_argument(
        "--probe-amount",
        type=int,
        default=DEFAULT_PROBE_AMOUNT,
        help=f"Объём probe в raw units токена (по умолчанию {DEFAULT_PROBE_AMOUNT})",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help=f"Путь к JSONL-отчёту (по умолчанию {DEFAULT_REPORT_PATH})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service = MonitorService(report_path=args.report)
    try:
        snapshot = service.start(
            mint=args.mint,
            take_pct=args.take,
            stop_pct=args.stop,
            entry=args.entry,
            interval_sec=args.interval,
            probe_amount=args.probe_amount,
            blocking=True,
        )
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        service.close()

    print(json.dumps({"ok": True, **snapshot}, ensure_ascii=False))
    return 0 if snapshot.get("outcome") in {"take", "miss"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
