"""Sovereign read-only shareholding registry PII-masking bridge."""

from __future__ import annotations

from . import masker
from .masker import (
    BUCKET_ORDER,
    EXCHANGE_NAME,
    ONPREM_BRIDGE_CIDR,
    PII_FIELD_NAMES,
    TIER_INSTITUTIONAL_1_TO_5PCT,
    TIER_RETAIL_UNDER_1PCT,
    TIER_STRATEGIC_OVER_5PCT,
    PIILeakageDetector,
    PIILeakageError,
    ShareholdingRegistryBridge,
    StructuredAuditLogger,
    open_readonly_registry,
)

__all__ = [
    "BUCKET_ORDER",
    "EXCHANGE_NAME",
    "ONPREM_BRIDGE_CIDR",
    "PII_FIELD_NAMES",
    "PIILeakageDetector",
    "PIILeakageError",
    "ShareholdingRegistryBridge",
    "StructuredAuditLogger",
    "TIER_INSTITUTIONAL_1_TO_5PCT",
    "TIER_RETAIL_UNDER_1PCT",
    "TIER_STRATEGIC_OVER_5PCT",
    "masker",
    "open_readonly_registry",
]
