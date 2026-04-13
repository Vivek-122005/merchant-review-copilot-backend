from collections.abc import Generator

from app.db.base import SessionLocal


def get_db() -> Generator:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
