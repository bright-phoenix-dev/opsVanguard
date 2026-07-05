"""
OpsVanguard — Configuration Module
===================================
Centralized environment schema using Pydantic Settings.
All configuration is loaded from environment variables or a .env file.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application-wide configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ── NVIDIA NIM LLM Configuration ──────────────────────────────────
    NVIDIA_API_KEY: str = Field(
        ...,
        description="API key for NVIDIA NIM gateway (nvapi-...)",
    )
    NVIDIA_BASE_URL: str = Field(
        default="https://integrate.api.nvidia.com/v1",
        description="Base URL for the NVIDIA NIM OpenAI-compatible endpoint",
    )
    NVIDIA_MODEL: str = Field(
        default="meta/llama-3.1-70b-instruct",
        description="Model identifier to use for LLM inference",
    )
    NVIDIA_MAX_TOKENS: int = Field(
        default=2048,
        description="Maximum tokens per LLM completion",
    )
    NVIDIA_TEMPERATURE: float = Field(
        default=0.3,
        description="Sampling temperature for LLM completions",
    )

    # ── MongoDB Configuration ─────────────────────────────────────────
    MONGODB_URI: str = Field(
        default="mongodb://localhost:27017",
        description="MongoDB connection URI",
    )
    MONGODB_DB_NAME: str = Field(
        default="opsvanguard",
        description="MongoDB database name for logs and state",
    )
    MONGODB_FALLBACK_MEMORY: bool = Field(
        default=True,
        description="Fall back to in-memory store if MongoDB is unreachable",
    )

    # ── SQL / SQLite Configuration ────────────────────────────────────
    SQL_DATABASE_PATH: str = Field(
        default="./infrastructure.db",
        description="Path to the SQLite infrastructure ledger database",
    )

    # ── Human-in-the-Loop Configuration ───────────────────────────────
    HITL_AUTO_APPROVE: bool = Field(
        default=False,
        description="Automatically approve remediation plans (for testing)",
    )
    HITL_TIMEOUT_SECONDS: int = Field(
        default=300,
        description="Timeout in seconds before HITL approval request expires",
    )

    # ── Application Settings ──────────────────────────────────────────
    LOG_LEVEL: str = Field(
        default="INFO",
        description="Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
    )
    APP_HOST: str = Field(default="0.0.0.0", description="FastAPI host")
    APP_PORT: int = Field(default=8000, description="FastAPI port")

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.upper()
        if upper not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {allowed}, got '{v}'")
        return upper


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached singleton Settings instance."""
    return Settings()
