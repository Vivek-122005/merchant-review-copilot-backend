import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]
if os.getenv("VERCEL"):
    DATA_DIR = Path("/tmp/merchant-review-data")
else:
    DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
SQLITE_DB_PATH = DATA_DIR / "merchant_review.db"
SQLALCHEMY_DATABASE_URL = f"sqlite:///{SQLITE_DB_PATH}"
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto")
PLAYWRIGHT_NAV_TIMEOUT_MS = int(os.getenv("PLAYWRIGHT_NAV_TIMEOUT_MS", "12000"))
WEB_USER_AGENT = os.getenv(
    "WEB_USER_AGENT",
    "MerchantReviewCopilot/0.1 (+https://local.dev/merchant-review-copilot)",
)
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:3000")

UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
