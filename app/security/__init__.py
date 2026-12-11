"""Тонкая обёртка над PII-vault: импорт из одного места."""

from app.security.pii_vault import EphemeralPIIVault

__all__ = ["EphemeralPIIVault"]
