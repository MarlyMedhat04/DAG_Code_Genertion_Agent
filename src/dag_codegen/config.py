"""Application configuration loaded from environment variables."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the DAG code generation platform.

    No secrets are hardcoded; API keys are loaded strictly from environment
    variables or a local `.env` file.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LLM configuration
    openai_api_key: SecretStr | None = Field(default=None)
    llm_model: str = Field(default="gpt-4o-mini", min_length=1)
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(default=90.0, gt=0.0, le=600.0)

    # Execution engine
    max_concurrency: int = Field(default=4, ge=1, le=32)
    default_max_retries: int = Field(default=2, ge=0, le=5)
    max_repair_rounds: int = Field(default=3, ge=0, le=10)
    task_timeout_seconds: float = Field(default=120.0, gt=0.0, le=900.0)

    # Workspace & persistence
    workspace_root: Path = Field(default=Path("./workspaces"))
    database_url: str = Field(default="sqlite:///./dag_codegen.db", min_length=1)

    # Validation
    playwright_headless: bool = Field(default=True)
    validation_server_timeout_seconds: float = Field(default=60.0, gt=0.0, le=300.0)

    # Logging
    log_level: str = Field(default="INFO")

    @property
    def has_openai_key(self) -> bool:
        return bool(
            self.openai_api_key is not None and self.openai_api_key.get_secret_value().strip()
        )


def get_settings() -> Settings:
    """Create a fresh Settings instance from the current environment."""
    return Settings()
