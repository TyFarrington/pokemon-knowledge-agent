"""The deterministic evaluator: one finished turn in, one `EvaluationResult` out.

    canonical = Facts.from_reference(session)        # once per process: reference.db is read-only
    evaluator = Evaluator(canonical)
    result = evaluator.evaluate(trace)               # trace: EvalTrace from the agent loop

Pipeline: extract atomic claims from the answer (L4) → check each against canonical reference.db
truth and, separately, against the evidence returned during the turn (L5) → count and score
(L7). No model, no network. `EvaluationResult` is the contract stores: it holds counts,
per-claim verdicts and versions, and never the trace's raw tool output.
"""

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel

from app.evaluator.claims import EXTRACTOR_VERSION, Claim, Extractor, Lexicon
from app.evaluator.facts import Facts
from app.evaluator.scoring import (
    METRIC_DEFINITION_VERSION,
    SCORE_FORMULA_VERSION,
    CaiResult,
    Counts,
    Scored,
    as_dict,
    compute_cai_v1,
    counts_from_verdicts,
    metric_values,
    na_reasons,
)
from app.evaluator.trace import EvalTrace, ToolStep, TraceRef
from app.evaluator.verify import CHECKER_VERSION, METHOD, check

EVALUATOR_VERSION = f"deterministic:{EXTRACTOR_VERSION}+{CHECKER_VERSION}"
# The reference.db tables each kind of claim is checked against.
SOURCE_TABLES: dict[str, list[str]] = {
    "types": ["pokemon_types", "types"],
    "stat": ["stats"],
    "ability": ["pokemon_abilities", "abilities"],
    "evolves_to": ["evolutions"],
    "evolves_from": ["evolutions"],
    "evolution_method": ["evolutions"],
    "matchup": ["type_efficacy", "pokemon_types"],
    "matchup_relation": ["type_efficacy", "pokemon_types"],
    "type_chart": ["type_efficacy"],
    "learns": ["pokemon_moves", "moves"],
    "learn_method": ["pokemon_moves", "moves"],
    "move_attr": ["moves", "types"],
    "rank": ["stats", "pokemon_types"],
    "count": ["pokemon_types"],
    "habitat": ["pokemon"],
    "color": ["pokemon"],
    "egg_groups": ["pokemon_egg_groups", "egg_groups"],
    "legendary": ["pokemon"],
    "compare": ["stats"],
    "scope": ["pokemon"],
}
Grounding = Literal["grounded", "not_grounded", "unassessable"]


class ClaimVerdict(BaseModel):
    kind: str
    text: str  # the sentence it came from (decides whether to persist it)
    span: tuple[int, int]  # the claim's own sentence (code points, end exclusive)
    spans: list[tuple[int, int]]  # that sentence first, then any earlier sentence it relies on
    subject: str | None
    args: dict[str, Any]
    status: Literal["supported", "contradicted", "unknown", "abstained"]
    reason: str
    method: str = METHOD
    grounding: Grounding
    grounding_reason: str
    # Where the verdicts came from: the reference.db tables that settle the claim, and the tool
    # calls of this turn whose own output states it (ids only, never the output).
    source_refs: list[str] = []
    evidence_refs: list[dict[str, Any]] = []

    @property
    def truth_assessable(self) -> bool:
        return self.status in ("supported", "contradicted")

    @property
    def grounding_assessable(self) -> bool:
        return self.grounding != "unassessable"


class MetricValue(BaseModel):
    numerator: int
    denominator: int
    value: float | None


class EvaluationResult(BaseModel):
    """What persists for one evaluated response (compact: no raw tool output)."""

    evaluation_id: uuid.UUID
    trace_id: uuid.UUID
    ref: TraceRef
    provider: str
    model: str
    outcome: str | None
    trace_complete: bool
    truncated_parts: list[str]
    evaluator_version: str
    metric_definition_version: str
    score_formula_version: str
    canonical_data_version: str | None
    semantic_judge_enabled: bool = False
    counts: dict[str, int]
    metrics: dict[str, MetricValue]
    cai: float | None
    na_reasons: list[str]
    claims: list[ClaimVerdict]
    duration_ms: float

    def scored(self) -> Scored:
        return Scored(
            counts=Counts(**self.counts),
            eligible=self.cai is not None,
            cohort_key=(
                self.metric_definition_version,
                self.score_formula_version,
                self.canonical_data_version or "",
                self.evaluator_version,
            ),
        )


class Evaluator:
    def __init__(self, canonical: Facts) -> None:
        if canonical.source != "reference":
            raise ValueError("the evaluator's truth must come from reference.db")
        self.canonical = canonical
        self.extractor = Extractor(Lexicon(canonical))

    @property
    def known_identifiers(self) -> frozenset[str]:
        """Every reference-data name the extractor knows (Pokémon, types, moves, abilities,
        items, egg groups, habitats, colours): what storage may keep as a claim's values."""
        if not hasattr(self, "_known"):
            self._known = frozenset(
                slug for kinds in self.extractor.lexicon.names.values() for slug in kinds.values()
            )
        return self._known

    def claims(self, answer: str, subject_hint: str | None = None) -> list[Claim]:
        return self.extractor.extract(answer, subject_hint)

    def judge(self, claim: Claim, evidence: Facts, evidence_lost: bool) -> ClaimVerdict:
        """Canonical truth and in-turn grounding for one claim, kept apart."""
        truth = check(claim, self.canonical)
        grounded = check(claim, evidence)
        if grounded.status == "supported":
            grounding: Grounding = "grounded"
        elif evidence_lost:  # part of this turn's evidence was cut: absence proves nothing
            grounding = "unassessable"
        else:
            grounding = "not_grounded"
        return ClaimVerdict(
            kind=claim.kind,
            text=claim.text,
            span=claim.span,
            spans=claim.spans,
            subject=claim.subject,
            args=claim.args,
            status="abstained" if truth.reason == "check_error" else truth.status,
            reason=truth.reason,
            grounding=grounding,
            grounding_reason=grounded.reason,
        )

    def evaluate(self, trace: EvalTrace, answer: str | None = None) -> EvaluationResult:
        """Evaluate a finished turn. `answer` overrides trace.answer (offline replay of a
        different answer against the same evidence)."""
        started = time.perf_counter()
        evidence = Facts.from_evidence(trace)
        evidence_lost = "tool_result" in trace.truncated_parts or "steps" in trace.truncated_parts
        per_step = [
            (s, Facts.from_evidence(trace.model_copy(update={"steps": [s]})))
            for s in trace.steps
            if isinstance(s, ToolStep) and s.result is not None
        ]
        verdicts = []
        for c in self.claims(answer if answer is not None else trace.answer, self._hint(trace)):
            v = self.judge(c, evidence, evidence_lost)
            v.source_refs = SOURCE_TABLES.get(c.kind, [])
            if v.grounding == "grounded":
                v.evidence_refs = [
                    {"tool_call_id": s.tool_call_id, "tool": s.name, "step_id": s.step_id}
                    for s, facts in per_step
                    if check(c, facts).status == "supported"
                ]
            verdicts.append(v)
        counts = counts_from_verdicts(
            (v.status, v.method, v.grounding, v.kind == "unparsed") for v in verdicts
        )
        reasons = na_reasons(
            counts,
            trace_complete=trace.complete,
            answered=trace.outcome == "answered",
            canonical_version=self.canonical.version,
        )
        cai: CaiResult = compute_cai_v1(counts, reasons)
        return EvaluationResult(
            evaluation_id=uuid.uuid4(),
            trace_id=trace.trace_id,
            ref=trace.ref,
            provider=trace.provider,
            model=trace.model,
            outcome=trace.outcome,
            trace_complete=trace.complete,
            truncated_parts=list(trace.truncated_parts),
            evaluator_version=EVALUATOR_VERSION,
            metric_definition_version=METRIC_DEFINITION_VERSION,
            score_formula_version=SCORE_FORMULA_VERSION,
            canonical_data_version=self.canonical.version,
            counts=as_dict(counts),
            metrics={
                k: MetricValue(numerator=r.numerator, denominator=r.denominator, value=r.value)
                for k, r in metric_values(counts).items()
            },
            cai=cai.value,
            na_reasons=list(cai.na_reasons),
            claims=verdicts,
            duration_ms=(time.perf_counter() - started) * 1000,
        )

    def _hint(self, trace: EvalTrace) -> str | None:
        """For a follow-up ("And how fast is it?"), the first Pokémon the turn's tools returned."""
        for step in trace.steps:
            if step.kind == "tool":
                for entity in step.entities:
                    if entity.startswith("pokemon:"):
                        pid = int(entity.split(":", 1)[1])
                        if pid in self.canonical.names_by_id:
                            return self.canonical.names_by_id[pid]
        return None
