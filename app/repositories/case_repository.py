from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    CaseDocExtractionRecord,
    CaseDecisionMemoRecord,
    CaseFileRecord,
    CaseRecord,
    CaseOverrideRecord,
    CaseRiskAssessmentRecord,
    CaseRiskScoreRecord,
    CaseWebInvestigationRecord,
)
from app.schemas import (
    CaseListItem,
    CaseStatus,
    DecisionMemo,
    DecisionOverride,
    DecisionOverrideCreate,
    DocAgentResult,
    MerchantCase,
    MerchantCaseCreate,
    RiskAgentResult,
    RiskScore,
    StoredFile,
    WebAgentResult,
)


class CaseRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save(self, payload: MerchantCaseCreate, files: list[StoredFile]) -> MerchantCase:
        case = CaseRecord(
            merchant_name=payload.merchant_name,
            business_description=payload.business_description,
            website_url=str(payload.website_url),
            category=payload.category,
            status=CaseStatus.PENDING.value,
        )
        case.files = [
            CaseFileRecord(
                filename=file.filename,
                content_type=file.content_type,
                relative_path=file.relative_path,
                size_bytes=file.size_bytes,
            )
            for file in files
        ]
        self.session.add(case)
        self.session.commit()
        self.session.refresh(case)
        return self._to_schema(case)

    def get(self, case_id: UUID | str) -> MerchantCase | None:
        normalized_case_id = str(case_id)
        case = (
            self.session.query(CaseRecord)
            .options(selectinload(CaseRecord.files))
            .filter(CaseRecord.id == normalized_case_id)
            .one_or_none()
        )
        if not case:
            return None
        return self._to_schema(case)

    def list_cases(self) -> list[CaseListItem]:
        case_records = (
            self.session.query(CaseRecord)
            .order_by(CaseRecord.created_at.desc())
            .all()
        )
        items: list[CaseListItem] = []
        for case in case_records:
            risk_score = self.get_risk_score(UUID(case.id))
            override = self.get_override(UUID(case.id))
            items.append(
                CaseListItem(
                    case_id=UUID(case.id),
                    merchant_name=case.merchant_name,
                    category=case.category,
                    status=case.status,
                    created_at=case.created_at,
                    routing_decision=risk_score.routing_decision if risk_score else None,
                    confidence_pct=risk_score.confidence_pct if risk_score else None,
                    override_decision=override.decision if override else None,
                )
            )
        return items

    def set_status(self, case_id: UUID | str, status: CaseStatus) -> MerchantCase | None:
        normalized_case_id = str(case_id)
        case = self.session.query(CaseRecord).filter(CaseRecord.id == normalized_case_id).one_or_none()
        if not case:
            return None
        case.status = status.value
        self.session.commit()
        self.session.refresh(case)
        return self.get(normalized_case_id)

    def save_doc_result(self, case_id: UUID, result: DocAgentResult) -> None:
        self._upsert_json_payload(
            model_cls=CaseDocExtractionRecord,
            case_id=case_id,
            payload_json=result.model_dump_json(),
        )

    def get_doc_result(self, case_id: UUID) -> DocAgentResult | None:
        record = self._get_json_record(CaseDocExtractionRecord, case_id)
        if not record:
            return None
        return DocAgentResult.model_validate_json(record.payload_json)

    def save_web_result(self, case_id: UUID, result: WebAgentResult) -> None:
        self._upsert_json_payload(
            model_cls=CaseWebInvestigationRecord,
            case_id=case_id,
            payload_json=result.model_dump_json(),
        )

    def get_web_result(self, case_id: UUID) -> WebAgentResult | None:
        record = self._get_json_record(CaseWebInvestigationRecord, case_id)
        if not record:
            return None
        return WebAgentResult.model_validate_json(record.payload_json)

    def save_risk_result(self, case_id: UUID, result: RiskAgentResult) -> None:
        self._upsert_json_payload(
            model_cls=CaseRiskAssessmentRecord,
            case_id=case_id,
            payload_json=result.model_dump_json(),
        )

    def get_risk_result(self, case_id: UUID) -> RiskAgentResult | None:
        record = self._get_json_record(CaseRiskAssessmentRecord, case_id)
        if not record:
            return None
        return RiskAgentResult.model_validate_json(record.payload_json)

    def save_risk_score(self, case_id: UUID, result: RiskScore) -> None:
        self._upsert_json_payload(
            model_cls=CaseRiskScoreRecord,
            case_id=case_id,
            payload_json=result.model_dump_json(),
        )

    def get_risk_score(self, case_id: UUID) -> RiskScore | None:
        record = self._get_json_record(CaseRiskScoreRecord, case_id)
        if not record:
            return None
        return RiskScore.model_validate_json(record.payload_json)

    def save_decision_memo(self, case_id: UUID, result: DecisionMemo) -> None:
        self._upsert_json_payload(
            model_cls=CaseDecisionMemoRecord,
            case_id=case_id,
            payload_json=result.model_dump_json(),
        )

    def get_decision_memo(self, case_id: UUID) -> DecisionMemo | None:
        record = self._get_json_record(CaseDecisionMemoRecord, case_id)
        if not record:
            return None
        return DecisionMemo.model_validate_json(record.payload_json)

    def save_override(self, case_id: UUID | str, payload: DecisionOverrideCreate) -> DecisionOverride:
        normalized_case_id = str(case_id)
        record = (
            self.session.query(CaseOverrideRecord)
            .filter(CaseOverrideRecord.case_id == normalized_case_id)
            .one_or_none()
        )
        if record:
            record.reviewer_name = payload.reviewer_name
            record.decision = payload.decision.value
            record.note = payload.note
        else:
            record = CaseOverrideRecord(
                case_id=normalized_case_id,
                reviewer_name=payload.reviewer_name,
                decision=payload.decision.value,
                note=payload.note,
            )
            self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return DecisionOverride(
            reviewer_name=record.reviewer_name,
            decision=record.decision,
            note=record.note,
            updated_at=record.updated_at,
        )

    def get_override(self, case_id: UUID) -> DecisionOverride | None:
        record = (
            self.session.query(CaseOverrideRecord)
            .filter(CaseOverrideRecord.case_id == str(case_id))
            .one_or_none()
        )
        if not record:
            return None
        return DecisionOverride(
            reviewer_name=record.reviewer_name,
            decision=record.decision,
            note=record.note,
            updated_at=record.updated_at,
        )

    def _get_json_record(self, model_cls, case_id: UUID):
        return self.session.query(model_cls).filter(model_cls.case_id == str(case_id)).one_or_none()

    def _upsert_json_payload(self, *, model_cls, case_id: UUID, payload_json: str) -> None:
        record = self._get_json_record(model_cls, case_id)
        if record:
            record.payload_json = payload_json
        else:
            record = model_cls(case_id=str(case_id), payload_json=payload_json)
            self.session.add(record)
        self.session.commit()

    def _to_schema(self, case: CaseRecord) -> MerchantCase:
        return MerchantCase(
            case_id=UUID(case.id),
            merchant_name=case.merchant_name,
            business_description=case.business_description,
            website_url=case.website_url,
            category=case.category,
            status=case.status,
            files=[
                StoredFile(
                    filename=file.filename,
                    content_type=file.content_type,
                    relative_path=file.relative_path,
                    size_bytes=file.size_bytes,
                )
                for file in case.files
            ],
            created_at=case.created_at,
            updated_at=case.updated_at,
        )
