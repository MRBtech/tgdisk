import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from tgdisk.console import main

if __name__ == "__main__":
    raise SystemExit(main())
