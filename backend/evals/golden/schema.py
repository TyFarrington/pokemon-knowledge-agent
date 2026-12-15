"""The offline golden benchmark's data contract.

A golden case is a question a person would actually ask, the facts a complete answer must
contain (read straight from reference.db with SQL, never through the agent's tools), and labelled
claims: `supported` (the data establishes it), `contradicted` (the data establishes otherwise:
one detail of a true fact changed) and `unknown` (the data can't settle it). A reference answer
is written from the supported claims, with each claim's character span, so claim extraction can
later be measured against it.

Everything is generated, deterministic and versioned. Nothing has been reviewed by a person yet
(`review_status`), which the metric dictionary requires before results are called human-labelled.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

Label = Literal["supported", "contradicted", "unknown"]
Split = Literal["calibration", "heldout"]
Intent = Literal[
    "lookup",
    "stats",
    "abilities",
    "evolution",
    "matchup",
    "type-chart",
    "comparison",
    "learnset",
    "move",
    "ranking",
    "count",
    "biology",
    "multi-turn",
    "out-of-scope",
]


class Fact(BaseModel):
    """One fact a complete answer must state, with where it came from."""

    id: str
    subject: str  # e.g. "pokemon:6", "type:fire", "move:53", "question"
    attribute: str  # e.g. "types", "speed", "evolves_to", "weak_to:rock"
    value: Any
    source: str  # the reference.db tables it was read from


class Perturbation(BaseModel):
    """How a contradicted claim differs from the fact it was made from."""

    attribute: str
    true_value: Any
    claimed_value: Any


class Claim(BaseModel):
    id: str
    text: str
    label: Label
    fact_ids: list[str] = []  # the facts that settle it (empty for unknown)
    perturbation: Perturbation | None = None  # contradicted claims only
    reason: str | None = None  # unknown claims: why the data can't settle it
    span: tuple[int, int] | None = None  # [start, end) in the reference answer, if it's there


class ReplayCall(BaseModel):
    """A tool call that can answer the case, used to replay it with no model at all."""

    tool: str
    arguments: dict[str, Any]


class GoldenCase(BaseModel):
    id: str
    intent: Intent
    template: str  # which question family produced it (leakage reporting)
    question: str
    turns: list[str] = []  # earlier user messages in the same conversation, asked first
    subjects: list[str]  # entity ids the case is about (the split is chosen by these)
    split: Split
    required_facts: list[Fact]
    claims: list[Claim]
    reference_answer: str
    acceptable_tools: list[str]
    replay_calls: list[ReplayCall]
    expect_decline: bool = False  # out of scope: a correct answer says the data doesn't have it


class SourceVersion(BaseModel):
    """The canonical data the facts were read from."""

    reference_fingerprint: str  # sha256 of the fact tables' rows, in a fixed order
    tables: dict[str, int]  # row counts
    scope: str


class GoldenDataset(BaseModel):
    dataset_id: str
    dataset_version: int
    generator_version: int
    review_status: Literal["generated-unreviewed", "human-reviewed"]
    source: SourceVersion
    split_rule: str
    cases: list[GoldenCase] = Field(min_length=1)
