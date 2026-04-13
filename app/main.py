from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.cases import router as cases_router
from app.core.config import FRONTEND_ORIGIN
from app.db.base import Base, engine


Base.metadata.create_all(bind=engine)

app = FastAPI(title="Merchant Review Copilot API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_ORIGIN, "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(cases_router)


@app.get("/health")
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}
