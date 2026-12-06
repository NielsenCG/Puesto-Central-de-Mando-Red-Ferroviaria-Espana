"""Configuración centralizada (12-factor): todo se lee de variables de entorno o de `.env`.

Ningún secreto vive en el código. Ver `.env.example`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Aplicación ---
    app_name: str = "Centro de Control Ferroviario IA"
    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    # --- Datos ---
    # live: APIs públicas (Trenalia + RadarDeTrenes). demo: simulador local reproducible.
    data_mode: Literal["live", "demo"] = "live"
    # Si las APIs fallan en el primer arranque, usar el simulador para no dejar la UI vacía.
    fallback_to_demo: bool = True
    poll_interval_s: int = Field(60, ge=15, description="Trenalia permite 120 req/min; 60 s es prudente")
    http_timeout_s: float = 20.0
    http_user_agent: str = "CentroControlFerroviarioIA/1.0 (proyecto academico)"
    trenalia_base_url: str = "https://trenalia.org/api/v1"
    radar_base_url: str = "https://radardetrenes.com/api/v1"
    db_path: Path = BASE_DIR / "data" / "trenes.db"
    history_retention_days: int = 14
    demo_seed: int = 2026
    demo_history_hours: int = 8

    # --- LLM / agentes ---
    # auto: usa Claude si hay ANTHROPIC_API_KEY; claude: fuerza Claude (p. ej. con `ant auth login`);
    # offline: agente determinista sin LLM (útil para tests y demos sin coste).
    llm_mode: Literal["auto", "claude", "offline"] = "auto"
    anthropic_api_key: str | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_max_tokens: int = 16000
    llm_enable_fallbacks: bool = True
    agent_max_iterations: int = 6
    sentinel_use_llm: bool = False

    # --- Guardrails ---
    max_question_chars: int = 1000
    rate_limit_per_minute: int = 20

    # --- RAG ---
    knowledge_base_dir: Path = BASE_DIR / "knowledge_base"
    rag_top_k: int = 4

    # --- UI / monitorización ---
    frontend_dir: Path = BASE_DIR / "frontend"
    grafana_url: str = "http://localhost:3000"
    prometheus_url: str = "http://localhost:9090"

    @property
    def llm_enabled(self) -> bool:
        if self.llm_mode == "offline":
            return False
        return self.llm_mode == "claude" or bool(self.anthropic_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
