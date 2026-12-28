import os
from pathlib import Path
from src.config import BASE_DIR
UFILES_DIR = Path(os.getenv("SHARING_DIR", BASE_DIR / "src/sharing/ufiles")).resolve()
