import sys
from pathlib import Path

SRC_DIR = Path(__file__).parent / "src"
sys.path.insert(0, str(SRC_DIR))

from scripts.monitor import main


if __name__ == "__main__":
    raise SystemExit(main())
