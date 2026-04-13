from __future__ import annotations

from app.schemas import RiskFlag, RiskScore, RoutingDecision, SeverityLevel


SEVERITY_WEIGHTS = {
    SeverityLevel.HIGH: 25,
    SeverityLevel.MEDIUM: 10,
    SeverityLevel.LOW: 5,
}


def compute_risk_score(flags: list[RiskFlag], agent_confidence: float) -> RiskScore:
    weighted_total = sum(SEVERITY_WEIGHTS.get(flag.severity, 0) for flag in flags)
    total_score = min(weighted_total, 100)

    if total_score <= 30:
        routing_decision = RoutingDecision.APPROVE
    elif total_score <= 70:
        routing_decision = RoutingDecision.NEEDS_REVIEW
    else:
        routing_decision = RoutingDecision.REJECT

    confidence_pct = max(0, min(100, round(agent_confidence * 100)))

    return RiskScore(
        total_score=total_score,
        routing_decision=routing_decision,
        confidence_pct=confidence_pct,
        contributing_flags=[flag.flag_id for flag in flags],
    )
