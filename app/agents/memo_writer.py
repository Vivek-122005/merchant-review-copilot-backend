from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas import (
    DecisionMemo,
    DocAgentResult,
    Finding,
    RiskAgentResult,
    RiskScore,
    RoutingDecision,
    SeverityLevel,
    WebAgentResult,
)
from app.services.structured_llm import StructuredLLMClient


class MemoFinding(BaseModel):
    title: str = Field(min_length=3, max_length=140)
    detail: str = Field(min_length=3)
    severity: SeverityLevel


class MemoDraft(BaseModel):
    recommendation: RoutingDecision
    confidence_pct: int = Field(ge=0, le=100)
    summary_paragraph: str
    key_findings: list[MemoFinding] = Field(default_factory=list)
    evidence_by_flag: dict[str, list[str]] = Field(default_factory=dict)
    human_verify_next: list[str] = Field(default_factory=list)


class MemoWriterAgent:
    agent_name = "memo_writer"

    def __init__(self) -> None:
        self.llm_client = StructuredLLMClient()

    def run(
        self,
        *,
        merchant_name: str | None,
        category: str,
        business_description: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
        risk_result: RiskAgentResult,
        risk_score: RiskScore,
    ) -> DecisionMemo:
        if self.llm_client.enabled:
            memo = self._generate_with_llm(
                merchant_name=merchant_name,
                category=category,
                business_description=business_description,
                doc_result=doc_result,
                web_result=web_result,
                risk_result=risk_result,
                risk_score=risk_score,
            )
            if memo:
                return memo

        return self._heuristic_memo(
            merchant_name=merchant_name,
            category=category,
            business_description=business_description,
            doc_result=doc_result,
            web_result=web_result,
            risk_result=risk_result,
            risk_score=risk_score,
        )

    def _generate_with_llm(
        self,
        *,
        merchant_name: str | None,
        category: str,
        business_description: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
        risk_result: RiskAgentResult,
        risk_score: RiskScore,
    ) -> DecisionMemo | None:
        response = self.llm_client.generate_json(
            system_prompt=(
                "You write concise merchant-review memos for human operators. "
                "Stay factual, evidence-linked, and operationally useful."
            ),
            user_prompt=(
                f"Merchant name: {merchant_name}\n"
                f"Category: {category}\n"
                f"Business description: {business_description}\n"
                f"Doc summary: {doc_result.model_dump()}\n"
                f"Web summary: {web_result.model_dump()}\n"
                f"Risk result: {risk_result.model_dump()}\n"
                f"Risk score: {risk_score.model_dump()}\n"
                "Write a reviewer memo with recommendation, short summary, key findings, evidence by flag, and specific human verification actions."
            ),
            response_model=MemoDraft,
        )
        if not isinstance(response, MemoDraft):
            return None

        return DecisionMemo(
            recommendation=response.recommendation,
            confidence_pct=response.confidence_pct,
            summary_paragraph=response.summary_paragraph,
            key_findings=[
                Finding(title=item.title, detail=item.detail, severity=item.severity)
                for item in response.key_findings
            ],
            evidence_by_flag=response.evidence_by_flag,
            human_verify_next=response.human_verify_next,
        )

    def _heuristic_memo(
        self,
        *,
        merchant_name: str | None,
        category: str,
        business_description: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
        risk_result: RiskAgentResult,
        risk_score: RiskScore,
    ) -> DecisionMemo:
        findings = [
            Finding(
                title=flag.title,
                detail=flag.description,
                severity=flag.severity,
            )
            for flag in risk_result.deduplicated_flags[:5]
        ]
        if not findings:
            findings = [
                Finding(
                    title="Low observed risk",
                    detail="Documents and website signals align with the submitted business profile.",
                    severity=SeverityLevel.LOW,
                )
            ]

        evidence_by_flag = {
            flag.flag_id: flag.evidence[:3]
            for flag in risk_result.deduplicated_flags
        }
        verify_next = self._build_verify_next(
            category=category,
            doc_result=doc_result,
            web_result=web_result,
            risk_result=risk_result,
        )
        merchant_label = merchant_name or doc_result.business_name or "This merchant"
        summary = (
            f"{merchant_label} is currently routed to {risk_score.routing_decision.value.replace('_', ' ').title()} "
            f"with confidence {risk_score.confidence_pct}%. "
            f"The review considered submitted documents, merchant website claims, and rule-first risk flags across onboarding and higher-risk screening signals. "
            f"Primary concerns: {self._primary_concern_text(risk_result)}."
        )

        return DecisionMemo(
            recommendation=risk_score.routing_decision,
            confidence_pct=risk_score.confidence_pct,
            summary_paragraph=summary,
            key_findings=findings,
            evidence_by_flag=evidence_by_flag,
            human_verify_next=verify_next,
        )

    def _primary_concern_text(self, risk_result: RiskAgentResult) -> str:
        if not risk_result.deduplicated_flags:
            return "no material risk flags were triggered"
        return "; ".join(flag.title.lower() for flag in risk_result.deduplicated_flags[:3])

    def _build_verify_next(
        self,
        *,
        category: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
        risk_result: RiskAgentResult,
    ) -> list[str]:
        actions: list[str] = []
        if "refund" in web_result.pages_missing:
            actions.append("Verify whether refund or cancellation policy is required for this merchant category and request the missing page.")
        if not web_result.contact_info_present:
            actions.append("Confirm an operator-usable contact email or phone number exists on the merchant website or onboarding form.")
        if doc_result.registration_ids == []:
            actions.append("Request or manually verify the merchant registration identifiers before approval.")
        if any(flag.flag_id == "category_mismatch" for flag in risk_result.deduplicated_flags):
            actions.append("Validate that the submitted category matches the actual product/service sold on the merchant website.")
        if not actions:
            actions.append("Spot-check the merchant website against uploaded documents and approve if the current evidence still aligns.")
        return actions
