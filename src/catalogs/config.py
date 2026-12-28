import os
from pathlib import Path
from src.config import BASE_DIR
UCATALOGS_DIR = Path(os.getenv("CATALOGS_DIR", BASE_DIR / "src/catalogs/ucatalogs")).resolve()
