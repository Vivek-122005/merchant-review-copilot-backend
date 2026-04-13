from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl


class CaseStatus(StrEnum):
    PENDING = "PENDING"
    EXTRACTING = "EXTRACTING"
    CRAWLING = "CRAWLING"
    SCORING = "SCORING"
    DONE = "DONE"
    FAILED = "FAILED"


class SeverityLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RoutingDecision(StrEnum):
    APPROVE = "APPROVE"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    REJECT = "REJECT"


class Finding(BaseModel):
    title: str = Field(min_length=3, max_length=140)
    detail: str = Field(min_length=3)
    severity: SeverityLevel


class StoredFile(BaseModel):
    filename: str
    content_type: str | None = None
    relative_path: str
    size_bytes: int = Field(ge=0)


class MerchantCaseCreate(BaseModel):
    merchant_name: str | None = Field(default=None, max_length=255)
    business_description: str = Field(min_length=10)
    website_url: HttpUrl
    category: str = Field(min_length=2, max_length=120)


class MerchantCase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    case_id: UUID
    merchant_name: str | None = None
    business_description: str
    website_url: HttpUrl
    category: str
    status: CaseStatus
    files: list[StoredFile] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AgentResult(BaseModel):
    agent_name: str
    confidence: float = Field(ge=0.0, le=1.0)
    raw_evidence: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ExtractedRegistrationId(BaseModel):
    id_type: Literal["PAN", "GST", "OTHER"]
    value: str


class DocAgentResult(AgentResult):
    business_name: str | None = None
    registration_ids: list[ExtractedRegistrationId] = Field(default_factory=list)
    address: str | None = None
    contact_email: EmailStr | None = None
    contact_phone: str | None = None
    declared_business_type: str | None = None
    source_files: list[str] = Field(default_factory=list)


class CrawledPage(BaseModel):
    url: str
    slug: str
    status_code: int | None = None
    exists: bool
    extracted_text: str | None = None


class WebAgentResult(AgentResult):
    homepage_url: str
    pages_found: list[str] = Field(default_factory=list)
    pages_missing: list[str] = Field(default_factory=list)
    crawled_pages: list[CrawledPage] = Field(default_factory=list)
    business_summary: str | None = None
    contact_info_present: bool = False
    detected_business_name: str | None = None


class RiskFlag(BaseModel):
    flag_id: str
    title: str
    description: str
    severity: SeverityLevel
    source: Literal["RULE", "LLM", "SYSTEM"]
    evidence: list[str] = Field(default_factory=list)


class RiskAgentResult(AgentResult):
    rule_flags: list[RiskFlag] = Field(default_factory=list)
    llm_flags: list[RiskFlag] = Field(default_factory=list)
    deduplicated_flags: list[RiskFlag] = Field(default_factory=list)
    declared_category_match: bool | None = None
    website_reachable: bool = True


class RiskScore(BaseModel):
    total_score: int = Field(ge=0, le=100)
    routing_decision: RoutingDecision
    confidence_pct: int = Field(ge=0, le=100)
    contributing_flags: list[str] = Field(default_factory=list)


class DecisionMemo(BaseModel):
    recommendation: RoutingDecision
    confidence_pct: int = Field(ge=0, le=100)
    summary_paragraph: str
    key_findings: list[Finding] = Field(default_factory=list)
    evidence_by_flag: dict[str, list[str]] = Field(default_factory=dict)
    human_verify_next: list[str] = Field(default_factory=list)


class DecisionOverride(BaseModel):
    reviewer_name: str | None = None
    decision: RoutingDecision
    note: str = Field(min_length=3)
    updated_at: datetime


class DecisionOverrideCreate(BaseModel):
    reviewer_name: str | None = Field(default=None, max_length=120)
    decision: RoutingDecision
    note: str = Field(min_length=3)


class CaseListItem(BaseModel):
    case_id: UUID
    merchant_name: str | None = None
    category: str
    status: CaseStatus
    created_at: datetime
    routing_decision: RoutingDecision | None = None
    confidence_pct: int | None = None
    override_decision: RoutingDecision | None = None


class CaseStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    case: MerchantCase
    doc_result: DocAgentResult | None = None
    web_result: WebAgentResult | None = None
    risk_result: RiskAgentResult | None = None
    risk_score: RiskScore | None = None
    decision_memo: DecisionMemo | None = None
    override: DecisionOverride | None = None
