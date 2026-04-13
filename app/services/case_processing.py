from __future__ import annotations

import asyncio
from uuid import UUID

from app.agents.doc_extractor import DocExtractorAgent
from app.agents.memo_writer import MemoWriterAgent
from app.agents.risk_checker import RiskCheckerAgent
from app.agents.web_investigator import WebInvestigatorAgent
from app.core.config import DATA_DIR
from app.db.base import SessionLocal
from app.repositories.case_repository import CaseRepository
from app.schemas import CaseStatus, DocAgentResult, RiskAgentResult, RiskScore, WebAgentResult
from app.services.risk_scoring import compute_risk_score


class MerchantReviewOrchestrator:
    def __init__(self) -> None:
        self.doc_agent = DocExtractorAgent()
        self.web_agent = WebInvestigatorAgent()
        self.risk_agent = RiskCheckerAgent()
        self.memo_agent = MemoWriterAgent()

    def run_case(self, case_id: str) -> None:
        session = SessionLocal()
        try:
            repository = CaseRepository(session)
            case = repository.get(case_id)
            if not case:
                return

            file_paths = [str(DATA_DIR / stored_file.relative_path) for stored_file in case.files]

            repository.set_status(case_id, CaseStatus.EXTRACTING)
            doc_result, web_result = asyncio.run(
                self._run_parallel_enrichment(
                    case_id=case.case_id,
                    repository=repository,
                    file_paths=file_paths,
                    website_url=str(case.website_url),
                )
            )

            repository.set_status(case_id, CaseStatus.SCORING)
            risk_result = self.risk_agent.run(
                category=case.category,
                business_description=case.business_description,
                doc_result=doc_result,
                web_result=web_result,
            )
            repository.save_risk_result(case.case_id, risk_result)

            risk_score = compute_risk_score(
                flags=risk_result.deduplicated_flags,
                agent_confidence=risk_result.confidence,
            )
            repository.save_risk_score(case.case_id, risk_score)

            memo = self.memo_agent.run(
                merchant_name=case.merchant_name,
                category=case.category,
                business_description=case.business_description,
                doc_result=doc_result,
                web_result=web_result,
                risk_result=risk_result,
                risk_score=risk_score,
            )
            repository.save_decision_memo(case.case_id, memo)
            repository.set_status(case.case_id, CaseStatus.DONE)
        except Exception:
            repository = CaseRepository(session)
            repository.set_status(case_id, CaseStatus.FAILED)
        finally:
            session.close()

    async def _run_parallel_enrichment(
        self,
        *,
        case_id: UUID | str,
        repository: CaseRepository,
        file_paths: list[str],
        website_url: str,
    ) -> tuple[DocAgentResult, WebAgentResult]:
        doc_task = asyncio.create_task(asyncio.to_thread(self._safe_doc_run, file_paths))
        web_task = asyncio.create_task(self._safe_web_run(website_url))

        doc_result: DocAgentResult | None = None
        web_result: WebAgentResult | None = None
        pending: set[asyncio.Task] = {doc_task, web_task}

        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)

            if doc_task in done and doc_result is None:
                doc_result = doc_task.result()
                repository.save_doc_result(case_id, doc_result)
                if web_result is None:
                    repository.set_status(case_id, CaseStatus.CRAWLING)

            if web_task in done and web_result is None:
                web_result = web_task.result()
                repository.save_web_result(case_id, web_result)
                if doc_result is None:
                    repository.set_status(case_id, CaseStatus.EXTRACTING)

        if doc_result is None:
            doc_result = self._safe_doc_run(file_paths)
            repository.save_doc_result(case_id, doc_result)

        if web_result is None:
            web_result = await self._safe_web_run(website_url)
            repository.save_web_result(case_id, web_result)

        return doc_result, web_result

    def _safe_doc_run(self, file_paths: list[str]) -> DocAgentResult:
        try:
            return self.doc_agent.run(file_paths)
        except Exception as exc:
            return DocAgentResult(
                agent_name=self.doc_agent.agent_name,
                confidence=0.0,
                raw_evidence=[],
                warnings=[f"Document extraction failed: {exc}"],
                source_files=file_paths,
            )

    async def _safe_web_run(self, website_url: str) -> WebAgentResult:
        try:
            return await self.web_agent.run(website_url)
        except Exception as exc:
            return WebAgentResult(
                agent_name=self.web_agent.agent_name,
                confidence=0.0,
                raw_evidence=[],
                warnings=[f"Website investigation failed: {exc}"],
                homepage_url=website_url,
                pages_found=[],
                pages_missing=["home", "about", "contact", "privacy", "refund", "terms"],
                crawled_pages=[],
                business_summary="Website investigation failed before content could be captured.",
                contact_info_present=False,
                detected_business_name=None,
            )


def run_case_pipeline(case_id: str) -> None:
    MerchantReviewOrchestrator().run_case(case_id)
