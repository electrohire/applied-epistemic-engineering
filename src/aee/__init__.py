"""Applied Epistemic Engineering primitives and workflow engine.

Copyright (c) 2026 ElectroHire Inc.
"""

from aee._version import __version__ as __version__
from aee.adapters.evaluator import EvaluatorAdapter, validate_evaluator_result
from aee.challenge import StressTester
from aee.engine import AEEEngine, Assessment
from aee.evidence_check import EvidenceFinding, EvidenceReport, check_evidence
from aee.execution import (
    DuplicateRecordError,
    ExecutionFinding,
    ExecutionIngestResult,
    ExecutionRecord,
    ExecutionRecordBook,
    ProducerClass,
    ingest_execution_record,
)
from aee.execution_check import (
    Applicability,
    ApplicabilityJudgment,
    CheckoutState,
    ExecutionOutcome,
    RecordOutcome,
    RequirementExecutionResult,
    check_requirement,
    compose_outcomes,
    date_freshness_class,
    effective_producer_class,
    judge_applicability,
)
from aee.execution_contract import (
    EXECUTION_CONTRACT_NAME,
    EXECUTION_CONTRACT_VERSION,
    ExecutionContractError,
    build_contract_envelope,
    load_contract_envelope,
)
from aee.gaps import GapEngine, GapEntry, GapRegister
from aee.graph import ClaimGraph
from aee.ledger import (
    DEFAULT_LEDGER_PATH,
    HashChainLedger,
    LedgerAnchor,
    LedgerVerification,
    assessment_content_digest,
)
from aee.model import (
    BundleValidationError,
    Claim,
    ClaimKind,
    ClaimStage,
    ClaimStatus,
    ConfidenceBand,
    Disposition,
    DispositionKind,
    Evidence,
    EvidenceDirection,
    EvidenceKind,
    FailureMode,
    IdentityEntry,
    IdentityKind,
    IdentityRegistry,
    Severity,
    SourceQuality,
    StageEvent,
    StageEventKind,
    Uncertainty,
    normalize_claim_id,
)
from aee.policy import AssessmentPolicy, ClaimVerdict, Verdict, verdict_ceiling
from aee.recovery import RecoveryOperator, RecoveryProposal, RecoveryStrategy
from aee.reliability import ProvenanceAnchor, ReliabilityTable, SourceRecord
from aee.review import ReviewItem, ReviewQueue, VerdictChange, build_review_queue
from aee.scoring import ClaimScore, ScoringEngine, canonical_evidence_identity
from aee.session import AEESession
from aee.sources import normalize_source_identity, source_identity

__all__ = [
    "DEFAULT_LEDGER_PATH",
    "EXECUTION_CONTRACT_NAME",
    "EXECUTION_CONTRACT_VERSION",
    "AEEEngine",
    "AEESession",
    "Applicability",
    "ApplicabilityJudgment",
    "Assessment",
    "AssessmentPolicy",
    "BundleValidationError",
    "CheckoutState",
    "Claim",
    "ClaimGraph",
    "ClaimKind",
    "ClaimScore",
    "ClaimStage",
    "ClaimStatus",
    "ClaimVerdict",
    "ConfidenceBand",
    "Disposition",
    "DispositionKind",
    "DuplicateRecordError",
    "EvaluatorAdapter",
    "Evidence",
    "EvidenceDirection",
    "EvidenceFinding",
    "EvidenceKind",
    "EvidenceReport",
    "ExecutionContractError",
    "ExecutionFinding",
    "ExecutionIngestResult",
    "ExecutionOutcome",
    "ExecutionRecord",
    "ExecutionRecordBook",
    "FailureMode",
    "GapEngine",
    "GapEntry",
    "GapRegister",
    "HashChainLedger",
    "IdentityEntry",
    "IdentityKind",
    "IdentityRegistry",
    "LedgerAnchor",
    "LedgerVerification",
    "ProducerClass",
    "ProvenanceAnchor",
    "RecordOutcome",
    "RecoveryOperator",
    "RecoveryProposal",
    "RecoveryStrategy",
    "ReliabilityTable",
    "RequirementExecutionResult",
    "ReviewItem",
    "ReviewQueue",
    "ScoringEngine",
    "Severity",
    "SourceQuality",
    "SourceRecord",
    "StageEvent",
    "StageEventKind",
    "StressTester",
    "Uncertainty",
    "Verdict",
    "VerdictChange",
    "assessment_content_digest",
    "build_contract_envelope",
    "build_review_queue",
    "canonical_evidence_identity",
    "check_evidence",
    "check_requirement",
    "compose_outcomes",
    "date_freshness_class",
    "effective_producer_class",
    "ingest_execution_record",
    "judge_applicability",
    "load_contract_envelope",
    "normalize_claim_id",
    "normalize_source_identity",
    "source_identity",
    "validate_evaluator_result",
    "verdict_ceiling",
]
