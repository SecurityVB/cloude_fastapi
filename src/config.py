import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR / "src" / ".env")
SECRET_KEY = os.environ["JWT_SECRET_KEY"]
if len(SECRET_KEY.encode()) < 32:
    raise RuntimeError("JWT_SECRET_KEY must contain at least 32 bytes")
DATABASE_URL = os.environ["DATABASE_URL"]
MAX_UPLOAD_REQUEST_BYTES = int(os.getenv("MAX_UPLOAD_REQUEST_BYTES", 1024 ** 3))
DEFAULT_QUOTA_BYTES = int(os.getenv("DEFAULT_QUOTA_BYTES", 5 * 1024 ** 3))
GLOBAL_STORAGE_LIMIT_BYTES = int(os.getenv("GLOBAL_STORAGE_LIMIT_BYTES", 20 * 1024 ** 3))
MIN_DISK_FREE_BYTES = int(os.getenv("MIN_DISK_FREE_BYTES", 512 * 1024 ** 2))
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "true").lower() == "true"
TRUSTED_ORIGINS = {value.rstrip("/") for value in os.getenv("TRUSTED_ORIGINS", "").split(",") if value}
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() != "false"
if MAX_UPLOAD_REQUEST_BYTES < 1 or DEFAULT_QUOTA_BYTES < 1 or GLOBAL_STORAGE_LIMIT_BYTES < 1 or MIN_DISK_FREE_BYTES < 0:
    raise RuntimeError("Storage limits must be positive")
