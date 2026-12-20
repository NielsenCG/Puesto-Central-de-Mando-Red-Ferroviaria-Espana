"""Configuración de la aplicación. Se lee de las variables de entorno o del archivo .env, hay un ejemplo en .env.example."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

RAIZ = Path(__file__).resolve().parent.parent


class Ajustes(BaseSettings):
    model_config = SettingsConfigDict(env_file=RAIZ / '.env', env_file_encoding='utf-8', extra='ignore')

    app_name: str = 'Centro de Control Ferroviario IA'
    log_level: str = 'INFO'

    # Datos
    data_mode: Literal['live', 'demo'] = 'live'
    fallback_to_demo: bool = True
    poll_interval_s: int = Field(60, ge=15)
    positions_interval_s: int = Field(10, ge=3)
    http_timeout_s: float = 20.0
    http_user_agent: str = 'CentroControlFerroviarioIA/1.0 (proyecto academico)'
    trenalia_base_url: str = 'https://trenalia.org/api/v1'
    radar_base_url: str = 'https://radardetrenes.com/api/v1'
    db_path: Path = RAIZ / 'data' / 'trenes.db'
    history_retention_days: int = 14
    demo_seed: int = 2026
    demo_history_hours: int = 8

    # Agente
    llm_mode: Literal['auto', 'claude', 'offline'] = 'auto'
    anthropic_api_key: str | None = None
    llm_model: str = 'claude-opus-5-5'
    llm_effort: Literal['low', 'medium', 'high', 'xhigh', 'max'] = 'medium'
    llm_max_tokens: int = 16000
    llm_enable_fallbacks: bool = True
    agent_max_iterations: int = 6
    sentinel_use_llm: bool = False
    max_question_chars: int = 1000
    rate_limit_per_minute: int = 20

    # Carpetas y enlaces
    knowledge_base_dir: Path = RAIZ / 'knowledge_base'
    frontend_dir: Path = RAIZ / 'frontend'
    grafana_url: str = 'http://localhost:3300'
    prometheus_url: str = 'http://localhost:9390'


cfg = Ajustes()


def usa_claude():
    if cfg.llm_mode == 'offline':
        return False
    return cfg.llm_mode == 'claude' or bool(cfg.anthropic_api_key)
