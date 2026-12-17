from getpass import getpass
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent / ".env"

jupiter_key = getpass("Enter your JUPITER API Key: ").strip()
helius_key = getpass("Enter your HELIUS API Key: ").strip()
private_key = getpass("Enter your WALLET PRIVATE Key: ").strip()

if not jupiter_key or not helius_key:
    raise SystemExit("Keys cannot be empty")

try:
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write(f"JUPITER_API_KEY={jupiter_key}\n")
        f.write(f"HELIUS_API_KEY={helius_key}\n")
        f.write(f"PRIVATE_KEY={private_key}\n")
except OSError as e:
    print(f"Config was not changed: {e}")
else:
    print("Config was successfully changed")