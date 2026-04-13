from __future__ import annotations

import re
from typing import Iterable

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from app.schemas import DocAgentResult, RiskAgentResult, RiskFlag, SeverityLevel, WebAgentResult
from app.services.structured_llm import StructuredLLMClient


class LLMRiskFlagList(BaseModel):
    flags: list[RiskFlag] = Field(default_factory=list)


class RiskCheckerAgent:
    agent_name = "risk_checker"
    HIGH_RISK_PATTERNS = {
        "guaranteed_returns": (
            SeverityLevel.HIGH,
            re.compile(r"(?i)\bguaranteed\b.{0,30}\breturns?\b|\bfixed monthly returns?\b|\block in profits\b"),
            "Website language suggests guaranteed investment outcomes or fixed returns.",
        ),
        "crypto_speculation": (
            SeverityLevel.MEDIUM,
            re.compile(r"(?i)\bcrypto\b|\btoken\b|\btrading signals?\b|\b100x\b"),
            "Website language leans toward speculative crypto activity or trading promotion.",
        ),
        "medical_claims": (
            SeverityLevel.MEDIUM,
            re.compile(r"(?i)\breverse burnout\b|\bboost metabolism\b|\belite performance\b|\bcure\b"),
            "Website makes strong wellness or medical-style claims that may need manual review.",
        ),
    }

    def __init__(self) -> None:
        self.llm_client = StructuredLLMClient()

    def run(
        self,
        *,
        category: str,
        business_description: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
    ) -> RiskAgentResult:
        rule_flags = self._build_rule_flags(
            category=category,
            business_description=business_description,
            doc_result=doc_result,
            web_result=web_result,
        )
        llm_flags, llm_warnings = self._build_llm_flags(
            category=category,
            business_description=business_description,
            doc_result=doc_result,
            web_result=web_result,
        )
        deduplicated_flags = self._deduplicate_flags([*rule_flags, *llm_flags])

        confidence = round(
            ((doc_result.confidence * 0.45) + (web_result.confidence * 0.45) + (0.10 if self.llm_client.enabled else 0.0)),
            2,
        )
        website_reachable = "home" in web_result.pages_found
        category_match = not any(flag.flag_id == "category_mismatch" for flag in rule_flags)

        return RiskAgentResult(
            agent_name=self.agent_name,
            confidence=min(confidence, 1.0),
            raw_evidence=self._build_evidence(doc_result=doc_result, web_result=web_result, flags=deduplicated_flags),
            warnings=llm_warnings,
            rule_flags=rule_flags,
            llm_flags=llm_flags,
            deduplicated_flags=deduplicated_flags,
            declared_category_match=category_match,
            website_reachable=website_reachable,
        )

    def _build_rule_flags(
        self,
        *,
        category: str,
        business_description: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
    ) -> list[RiskFlag]:
        flags: list[RiskFlag] = []
        website_text = " ".join(
            filter(None, [web_result.business_summary, *(page.extracted_text or "" for page in web_result.crawled_pages)])
        )

        if "home" not in web_result.pages_found:
            flags.append(
                self._flag(
                    flag_id="website_unreachable",
                    title="Website unreachable",
                    description="Homepage could not be reached successfully, so website claims remain unverified.",
                    severity=SeverityLevel.HIGH,
                    source="RULE",
                    evidence=web_result.raw_evidence[:2],
                )
            )

        if self._business_names_mismatch(doc_result.business_name, web_result.detected_business_name):
            flags.append(
                self._flag(
                    flag_id="name_mismatch",
                    title="Business name mismatch",
                    description="The extracted document business name does not closely match the website business identity.",
                    severity=SeverityLevel.HIGH,
                    source="RULE",
                    evidence=list(
                        filter(
                            None,
                            [
                                f"Docs: {doc_result.business_name}",
                                f"Website: {web_result.detected_business_name}",
                            ],
                        )
                    ),
                )
            )

        missing_policy_pages = [slug for slug in ("privacy", "refund", "terms") if slug in web_result.pages_missing]
        if missing_policy_pages:
            severity = SeverityLevel.HIGH if {"privacy", "refund"}.intersection(missing_policy_pages) else SeverityLevel.MEDIUM
            flags.append(
                self._flag(
                    flag_id="missing_policy_pages",
                    title="Missing policy pages",
                    description="Critical trust or compliance pages are missing from the merchant website.",
                    severity=severity,
                    source="RULE",
                    evidence=[f"Missing: {', '.join(missing_policy_pages)}"],
                )
            )

        if not web_result.contact_info_present:
            flags.append(
                self._flag(
                    flag_id="missing_contact_info",
                    title="No clear contact information",
                    description="The website does not expose obvious contact email or phone details.",
                    severity=SeverityLevel.MEDIUM,
                    source="RULE",
                    evidence=web_result.raw_evidence[:2],
                )
            )

        if self._category_mismatch(category=category, business_description=business_description, website_text=website_text):
            flags.append(
                self._flag(
                    flag_id="category_mismatch",
                    title="Category mismatch",
                    description="The submitted category does not align with the website's stated products or services.",
                    severity=SeverityLevel.HIGH,
                    source="RULE",
                    evidence=[f"Declared category: {category}", f"Website summary: {web_result.business_summary or 'Unavailable'}"],
                )
            )

        if doc_result.confidence < 0.4:
            flags.append(
                self._flag(
                    flag_id="weak_document_extraction",
                    title="Low-confidence document extraction",
                    description="The system could not confidently extract core KYC fields from the uploaded documents.",
                    severity=SeverityLevel.MEDIUM,
                    source="RULE",
                    evidence=doc_result.raw_evidence[:2] or ["No document evidence extracted."],
                )
            )

        flags.extend(self._high_risk_keyword_flags(website_text))
        return flags

    def _build_llm_flags(
        self,
        *,
        category: str,
        business_description: str,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
    ) -> tuple[list[RiskFlag], list[str]]:
        if not self.llm_client.enabled:
            return [], ["Structured LLM risk escalation unavailable; skipped LLM-specific flagging."]

        llm_response = self.llm_client.generate_json(
            system_prompt=(
                "You are a fintech merchant-risk analyst. Review the evidence and identify only grounded, merchant-risk signals. "
                "Return concise risk flags with evidence from the input. Do not invent facts."
            ),
            user_prompt=(
                f"Category: {category}\n"
                f"Business description: {business_description}\n"
                f"Doc business name: {doc_result.business_name}\n"
                f"Doc business type: {doc_result.declared_business_type}\n"
                f"Website summary: {web_result.business_summary}\n"
                f"Website pages found: {', '.join(web_result.pages_found)}\n"
                f"Website pages missing: {', '.join(web_result.pages_missing)}\n"
                f"Document evidence: {doc_result.raw_evidence[:3]}\n"
                f"Website evidence: {web_result.raw_evidence[:4]}\n"
                "Return additional suspicious patterns only if supported, such as vague claims, unverifiable services, or risky language."
            ),
            response_model=LLMRiskFlagList,
        )
        if not isinstance(llm_response, LLMRiskFlagList):
            return [], ["Structured LLM risk escalation returned no structured response."]

        normalized_flags = []
        for index, flag in enumerate(llm_response.flags):
            normalized_flags.append(
                RiskFlag(
                    flag_id=flag.flag_id or f"llm_flag_{index}",
                    title=flag.title,
                    description=flag.description,
                    severity=flag.severity,
                    source="LLM",
                    evidence=flag.evidence,
                )
            )
        return normalized_flags, []

    def _deduplicate_flags(self, flags: Iterable[RiskFlag]) -> list[RiskFlag]:
        deduped: dict[str, RiskFlag] = {}
        for flag in flags:
            key = flag.flag_id or self._normalize_key(flag.title)
            if key not in deduped:
                deduped[key] = flag
                continue
            existing = deduped[key]
            evidence = list(dict.fromkeys([*existing.evidence, *flag.evidence]))
            severity = flag.severity if self._severity_rank(flag.severity) > self._severity_rank(existing.severity) else existing.severity
            source = existing.source if existing.source == "RULE" else flag.source
            deduped[key] = RiskFlag(
                flag_id=existing.flag_id,
                title=existing.title,
                description=existing.description,
                severity=severity,
                source=source,
                evidence=evidence,
            )
        return list(deduped.values())

    def _business_names_mismatch(self, doc_name: str | None, web_name: str | None) -> bool:
        if not doc_name or not web_name:
            return False
        return fuzz.token_sort_ratio(doc_name, web_name) < 65

    def _category_mismatch(self, *, category: str, business_description: str, website_text: str) -> bool:
        website_text_lower = website_text.lower()
        description_lower = business_description.lower()
        category_lower = category.lower()
        if category_lower in website_text_lower:
            return False
        category_keywords = set(re.findall(r"[a-zA-Z]+", category_lower))
        evidence_text = f"{description_lower} {website_text_lower}"
        overlap = sum(1 for keyword in category_keywords if keyword in evidence_text)
        return overlap == 0 and bool(website_text_lower.strip())

    def _build_evidence(
        self,
        *,
        doc_result: DocAgentResult,
        web_result: WebAgentResult,
        flags: list[RiskFlag],
    ) -> list[str]:
        evidence = [
            *(doc_result.raw_evidence[:2]),
            *(web_result.raw_evidence[:3]),
        ]
        evidence.extend(
            f"{flag.flag_id}: {' | '.join(flag.evidence[:2])}" for flag in flags if flag.evidence
        )
        return evidence[:10]

    def _high_risk_keyword_flags(self, website_text: str) -> list[RiskFlag]:
        flags: list[RiskFlag] = []
        for flag_id, (severity, pattern, description) in self.HIGH_RISK_PATTERNS.items():
            match = pattern.search(website_text)
            if not match:
                continue
            flags.append(
                self._flag(
                    flag_id=flag_id,
                    title=flag_id.replace("_", " ").title(),
                    description=description,
                    severity=severity,
                    source="RULE",
                    evidence=[match.group(0)],
                )
            )
        return flags

    def _flag(
        self,
        *,
        flag_id: str,
        title: str,
        description: str,
        severity: SeverityLevel,
        source: str,
        evidence: list[str],
    ) -> RiskFlag:
        return RiskFlag(
            flag_id=flag_id,
            title=title,
            description=description,
            severity=severity,
            source=source,
            evidence=evidence,
        )

    def _severity_rank(self, severity: SeverityLevel) -> int:
        return {
            SeverityLevel.LOW: 1,
            SeverityLevel.MEDIUM: 2,
            SeverityLevel.HIGH: 3,
        }[severity]

    def _normalize_key(self, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
