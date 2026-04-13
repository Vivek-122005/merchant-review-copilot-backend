from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import UPLOADS_DIR
from app.schemas import StoredFile


async def persist_uploads(case_folder_name: str, files: list[UploadFile]) -> list[StoredFile]:
    case_dir = UPLOADS_DIR / case_folder_name
    case_dir.mkdir(parents=True, exist_ok=True)

    stored_files: list[StoredFile] = []
    for upload in files:
        unique_name = f"{uuid4()}-{Path(upload.filename or 'upload').name}"
        destination = case_dir / unique_name
        content = await upload.read()
        destination.write_bytes(content)
        stored_files.append(
            StoredFile(
                filename=upload.filename or unique_name,
                content_type=upload.content_type,
                relative_path=str(destination.relative_to(UPLOADS_DIR.parent)),
                size_bytes=len(content),
            )
        )
    return stored_files
