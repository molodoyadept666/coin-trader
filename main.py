import sys
from pathlib import Path

SRC_DIR = Path(__file__).parent / "src"
sys.path.insert(0, str(SRC_DIR))


def main() -> None:
    from web.app import create_app

    app = create_app()
    # Слушаем только localhost: торговый API не должен быть доступен извне.
    app.run(host="127.0.0.1", port=8000, threaded=True, debug=False)


if __name__ == "__main__":
    main()
