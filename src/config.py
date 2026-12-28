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
TRUSTED_ORIGINS = {value.rstrip("/") for value in os.getenv("TRUSTED_ORIGINS", "").split(",") if value}
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() != "false"
if MAX_UPLOAD_REQUEST_BYTES < 1 or DEFAULT_QUOTA_BYTES < 1:
    raise RuntimeError("Storage limits must be positive")
