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
    "AEEEngine",
    "AEESession",
    "Assessment",
    "AssessmentPolicy",
    "BundleValidationError",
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
    "ExecutionFinding",
    "ExecutionIngestResult",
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
    "RecoveryOperator",
    "RecoveryProposal",
    "RecoveryStrategy",
    "ReliabilityTable",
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
    "build_review_queue",
    "canonical_evidence_identity",
    "check_evidence",
    "ingest_execution_record",
    "normalize_claim_id",
    "normalize_source_identity",
    "source_identity",
    "validate_evaluator_result",
    "verdict_ceiling",
]
