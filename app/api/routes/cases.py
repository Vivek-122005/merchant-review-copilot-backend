from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.repositories.case_repository import CaseRepository
from app.schemas import CaseListItem, CaseStatus, CaseStatusResponse, DecisionOverrideCreate, MerchantCaseCreate
from app.services.case_processing import run_case_pipeline
from app.services.db import get_db
from app.services.storage import persist_uploads


router = APIRouter(prefix="/cases", tags=["cases"])


@router.post("", response_model=dict[str, str])
async def create_case(
    background_tasks: BackgroundTasks,
    merchant_name: str | None = Form(default=None),
    business_description: str = Form(...),
    website_url: str = Form(...),
    category: str = Form(...),
    files: list[UploadFile] = File(default_factory=list),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    payload = MerchantCaseCreate(
        merchant_name=merchant_name,
        business_description=business_description,
        website_url=website_url,
        category=category,
    )
    case_folder_name = str(uuid4())
    stored_files = await persist_uploads(case_folder_name=case_folder_name, files=files)
    repository = CaseRepository(db)
    case = repository.save(payload, stored_files)

    background_tasks.add_task(run_case_pipeline, str(case.case_id))

    return {"case_id": str(case.case_id), "status": CaseStatus.PENDING.value}


@router.get("", response_model=list[CaseListItem])
def list_cases(db: Session = Depends(get_db)) -> list[CaseListItem]:
    repository = CaseRepository(db)
    return repository.list_cases()


@router.get("/{case_id}", response_model=CaseStatusResponse)
def get_case(case_id: str, db: Session = Depends(get_db)) -> CaseStatusResponse:
    repository = CaseRepository(db)
    try:
        case = repository.get(case_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid case_id.") from exc

    if not case:
        raise HTTPException(status_code=404, detail="Case not found.")

    doc_result = repository.get_doc_result(case.case_id)
    web_result = repository.get_web_result(case.case_id)
    risk_result = repository.get_risk_result(case.case_id)
    risk_score = repository.get_risk_score(case.case_id)
    decision_memo = repository.get_decision_memo(case.case_id)
    override = repository.get_override(case.case_id)
    return CaseStatusResponse(
        case=case,
        doc_result=doc_result,
        web_result=web_result,
        risk_result=risk_result,
        risk_score=risk_score,
        decision_memo=decision_memo,
        override=override,
    )


@router.post("/{case_id}/override", response_model=CaseStatusResponse)
def override_case(case_id: str, payload: DecisionOverrideCreate, db: Session = Depends(get_db)) -> CaseStatusResponse:
    repository = CaseRepository(db)
    case = repository.get(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found.")

    repository.save_override(case.case_id, payload)
    return get_case(case_id=case_id, db=db)
