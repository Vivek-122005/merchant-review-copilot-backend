from __future__ import annotations

import asyncio
import time
from uuid import uuid4

from fastapi import BackgroundTasks

from app.agents.doc_extractor import DocExtractorAgent
from app.services.case_processing import MerchantReviewOrchestrator
from app.schemas import CaseStatus, DocAgentResult, WebAgentResult


def test_create_case_enqueues_pipeline_even_without_files(monkeypatch):
    from app.api.routes import cases as cases_route

    case_id = str(uuid4())

    async def fake_persist_uploads(*, case_folder_name: str, files: list):
        return []

    class FakeCase:
        def __init__(self, value: str) -> None:
            self.case_id = value

    class FakeRepository:
        def __init__(self, db) -> None:
            self.db = db

        def save(self, payload, files):
            return FakeCase(case_id)

    monkeypatch.setattr(cases_route, "persist_uploads", fake_persist_uploads)
    monkeypatch.setattr(cases_route, "CaseRepository", FakeRepository)

    tasks = BackgroundTasks()
    result = asyncio.run(
        cases_route.create_case(
            background_tasks=tasks,
            merchant_name="No Docs Merchant",
            business_description="A merchant with only website submission for onboarding flow.",
            website_url="https://example.com",
            category="services",
            files=[],
            db=object(),
        )
    )

    assert result["case_id"] == case_id
    assert result["status"] == CaseStatus.PENDING.value
    assert len(tasks.tasks) == 1
    task = tasks.tasks[0]
    assert task.func is cases_route.run_case_pipeline
    assert task.args == (case_id,)


def test_pdf_text_extraction_falls_back_to_ocr_when_native_text_is_empty(tmp_path, monkeypatch):
    pdf_path = tmp_path / "scanned.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%stub")

    agent = DocExtractorAgent()
    monkeypatch.setattr(agent, "_extract_pdf_text", lambda path: "")
    monkeypatch.setattr(agent, "_extract_with_ocr", lambda path: "OCR extracted text")

    extracted = agent._extract_text(pdf_path)

    assert extracted == "OCR extracted text"


class _TrackingRepository:
    def __init__(self) -> None:
        self.statuses: list[CaseStatus] = []
        self.doc_saved = False
        self.web_saved = False

    def set_status(self, case_id, status: CaseStatus) -> None:
        self.statuses.append(status)

    def save_doc_result(self, case_id, result: DocAgentResult) -> None:
        self.doc_saved = True

    def save_web_result(self, case_id, result: WebAgentResult) -> None:
        self.web_saved = True


def _sample_doc_result() -> DocAgentResult:
    return DocAgentResult(
        agent_name="doc_extractor",
        confidence=0.5,
        raw_evidence=["doc evidence"],
        source_files=["/tmp/doc.pdf"],
    )


def _sample_web_result() -> WebAgentResult:
    return WebAgentResult(
        agent_name="web_investigator",
        confidence=0.6,
        raw_evidence=["web evidence"],
        homepage_url="https://example.com/",
        pages_found=["home"],
        pages_missing=["about", "contact", "privacy", "refund", "terms"],
        crawled_pages=[],
        business_summary="Example merchant website",
        contact_info_present=True,
        detected_business_name="Example",
    )


def test_parallel_status_switches_to_crawling_when_doc_finishes_first(monkeypatch):
    orchestrator = MerchantReviewOrchestrator()
    repository = _TrackingRepository()

    monkeypatch.setattr(orchestrator, "_safe_doc_run", lambda paths: _sample_doc_result())

    async def slow_web(_url: str) -> WebAgentResult:
        await asyncio.sleep(0.03)
        return _sample_web_result()

    monkeypatch.setattr(orchestrator, "_safe_web_run", slow_web)

    doc_result, web_result = asyncio.run(
        orchestrator._run_parallel_enrichment(
            case_id="case-1",
            repository=repository,
            file_paths=["/tmp/doc.pdf"],
            website_url="https://example.com",
        )
    )

    assert doc_result.agent_name == "doc_extractor"
    assert web_result.agent_name == "web_investigator"
    assert repository.doc_saved is True
    assert repository.web_saved is True
    assert repository.statuses == [CaseStatus.CRAWLING]


def test_parallel_status_remains_extracting_when_web_finishes_first(monkeypatch):
    orchestrator = MerchantReviewOrchestrator()
    repository = _TrackingRepository()

    def slow_doc(_paths: list[str]) -> DocAgentResult:
        time.sleep(0.03)
        return _sample_doc_result()

    monkeypatch.setattr(orchestrator, "_safe_doc_run", slow_doc)

    async def fast_web(_url: str) -> WebAgentResult:
        return _sample_web_result()

    monkeypatch.setattr(orchestrator, "_safe_web_run", fast_web)

    doc_result, web_result = asyncio.run(
        orchestrator._run_parallel_enrichment(
            case_id="case-2",
            repository=repository,
            file_paths=["/tmp/doc.pdf"],
            website_url="https://example.com",
        )
    )

    assert doc_result.agent_name == "doc_extractor"
    assert web_result.agent_name == "web_investigator"
    assert repository.doc_saved is True
    assert repository.web_saved is True
    assert repository.statuses == [CaseStatus.EXTRACTING]
