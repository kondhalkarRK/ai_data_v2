"""Application settings.

Every value comes from the environment. This module is the single replacement for the
legacy ``config/settings.py``, which read Streamlit secrets first and then fell back to
environment variables.
"""

from __future__ import annotations

import os
import secrets
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# config.py lives at apps/api/app/core/config.py → APP_ROOT is apps/api.
# In Docker the image WORKDIR is /app, which has no grandparent (only /).
APP_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = APP_ROOT.parents[1] if len(APP_ROOT.parents) > 1 else APP_ROOT


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class Industry(StrEnum):
    """The two supported analytics industries.

    Adding an industry means adding a semantic pack, a database URL and a member here.
    """

    AUTOMOTIVE = "automotive"
    INSURANCE = "insurance"


# NoDecode stops pydantic-settings from attempting to JSON-parse the raw environment
# value, so `_parse_csv` below receives the comma-separated string the .env file holds.
CsvList = Annotated[list[str], NoDecode, Field(default_factory=list)]


def _split_csv(value: object) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in str(value).split(",") if part.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", APP_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- runtime -----------------------------------------------------------
    environment: Environment = Environment.DEVELOPMENT
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"  # noqa: S104 - bound inside a container, not on a host
    api_port: int = 8000
    app_name: str = "Ask DB"
    api_v1_prefix: str = "/api/v1"

    # --- security ----------------------------------------------------------
    jwt_secret_key: SecretStr = SecretStr("")
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_access_ttl_minutes: int = Field(default=15, ge=1, le=120)
    jwt_refresh_ttl_days: int = Field(default=14, ge=1, le=90)
    jwt_issuer: str = "nql-insight"
    jwt_audience: str = "nql-insight-web"

    # Empty = host-only cookie. "localhost" as Domain= is rejected by Chromium.
    cookie_domain: str = ""
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    csrf_header_name: str = "x-csrf-token"

    cors_allowed_origins: CsvList
    trusted_hosts: CsvList

    rate_limit_login_per_minute: int = Field(default=5, ge=1)
    rate_limit_api_per_minute: int = Field(default=120, ge=1)

    # Optional TLS override for providers behind a corporate proxy or self-signed CA.
    # Default is secure verification. Use SSL_VERIFY=false only for local dev.
    ssl_verify: bool = True
    ssl_cert_file: str = ""

    # TEMPORARY local testing only. When true, API routes skip JWT/CSRF and act as the
    # first active admin. Refused in production. Pair with NEXT_PUBLIC_AUTH_BYPASS on web.
    auth_bypass: bool = False
    ask_me_augmented_dashboard_enabled: bool = True
    ask_me_askwiz_enabled: bool = True
    ask_me_analytics_workspace_enabled: bool = False
    ask_me_askbi_enabled: bool = False
    ask_me_askbi_advanced_enabled: bool = False
    askwiz_timezone: str = "Asia/Kolkata"
    askwiz_run_timeout_seconds: int = Field(default=20, ge=5, le=60)

    # --- scheduled report delivery (AskBI reports by email over SMTP) --------------
    # Off unless enabled and an SMTP host and sender are set. Reports run as their owner,
    # with the owner's current region access, at send time.
    scheduled_delivery_enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=20, ge=1, le=120)
    # Comma-separated domains recipients may use (e.g. "example.com,example.in").
    # Empty = only the owner's own email domain, so data can't be mailed outside it.
    smtp_allowed_recipient_domains: str = ""
    delivery_max_recipients: int = Field(default=20, ge=1, le=100)
    delivery_poll_seconds: int = Field(default=60, ge=10, le=3600)

    @property
    def delivery_configured(self) -> bool:
        return bool(self.scheduled_delivery_enabled and self.smtp_host and self.smtp_from)

    # --- databases ---------------------------------------------------------
    app_database_url: str = "postgresql+psycopg://askdb_app:askdb_app@localhost:5432/askdb_app"
    # Runtime analytics URLs must stay SELECT-only (askdb_reader).
    automotive_database_url: str = (
        "postgresql+psycopg://askdb_reader:askdb_reader@localhost:5432/askdb_automotive"
    )
    insurance_database_url: str = (
        "postgresql+psycopg://askdb_reader:askdb_reader@localhost:5432/askdb_insurance"
    )
    # Migration/seed URLs use askdb_owner so the reader never needs DDL/DML rights.
    automotive_migrate_database_url: str = (
        "postgresql+psycopg://askdb_owner:askdb_owner@localhost:5432/askdb_automotive"
    )
    insurance_migrate_database_url: str = (
        "postgresql+psycopg://askdb_owner:askdb_owner@localhost:5432/askdb_insurance"
    )
    default_industry: Industry = Industry.INSURANCE

    db_pool_min_size: int = Field(default=1, ge=0)
    db_pool_max_size: int = Field(default=10, ge=1)
    db_connect_timeout_seconds: int = Field(default=10, ge=1)
    sql_statement_timeout_seconds: int = Field(default=30, ge=1, le=300)
    sql_max_result_rows: int = Field(default=1000, ge=1, le=100_000)
    sql_preview_page_size: int = Field(default=50, ge=1, le=500)
    # Interactive NLQ budgets (Chat Window) — tighter than warehouse batch jobs.
    nlq_sql_timeout_seconds: int = Field(default=10, ge=1, le=120)
    nlq_llm_timeout_seconds: int = Field(default=8, ge=1, le=60)
    # Rows shown per chat answer. The query fetches one extra row to report truncation
    # honestly; ranking questions keep their own Top-N limit.
    # Fits a two-way split (about 15 brands x 24 months) without cutting the totals off.
    nlq_default_result_limit: int = Field(default=500, ge=1, le=1000)
    nlq_llm_max_retries: int = Field(default=1, ge=0, le=3)
    # Complex analytics (top-N per group, growth, running totals) when an LLM key is set:
    # llm_first = planner spec -> LLM SQL -> validate -> repair, governed SQL as fallback;
    # governed_first = governed SQL whenever the semantic compiler has it (default: a
    # governed answer is never replaced by AI-written SQL).
    nlq_llm_reasoning_mode: Literal["llm_first", "governed_first"] = "governed_first"
    # Chat SQL compiler (CHAT_ENGINE): v2 (default) = the Analytics Builder compiler, driven by
    # the semantic pack, with the v1 templates answering only what v2 declines; v1 = templates
    # only (instant rollback); shadow = v1 answers, v2 compiles alongside and is logged.
    chat_engine: Literal["v1", "shadow", "v2"] = "v2"
    # Phase 8 (CHAT_AI_PLAN): the AI reads the question into a checked plan; the compiler
    # writes SQL. off = rules only; shadow = rules answer, the AI plan is logged beside them;
    # rescue = the AI plan is tried only where the rules would ask or give up; primary = the
    # AI plan first for new questions, rules as the fallback (labelled). Primary is the
    # default: the AI reads every new data question; rules and the semantic layer support it.
    chat_ai_plan: Literal["off", "shadow", "rescue", "primary"] = "primary"
    # AI-written SQL (the escape lane when no compiler shape fits, and AI repair of SQL the
    # database rejected). Off: with the AI planning (primary), answers come only from the
    # governed compiler; a question it can't shape is asked back instead. Opt in to allow it
    # (always labelled "AI-generated").
    chat_ai_sql_enabled: bool = False
    # Plan cache: an AI reading of the exact same question is reused for this many days (the
    # SQL still runs on fresh data). Dropped when the pack or prompt changes, or on thumbs-down.
    # 0 turns it off.
    chat_plan_cache_days: int = Field(default=30, ge=0, le=365)
    # Let the LLM rephrase a question into governed vocabulary before asking the user.
    nlq_llm_interpretation: bool = True
    # Entity Catalog refresh in the background at startup (best effort, per industry).
    catalog_refresh_on_startup: bool = True
    llm_fallback_model: str = ""
    # Chat answer cache (exact question, per user + region access). Still dropped early when
    # the data's as-of date changes, on catalog refresh, admin clear or restart.
    query_cache_ttl_seconds: int = Field(default=86_400, ge=30, le=7 * 86_400)
    query_cache_max_entries: int = Field(default=1000, ge=50, le=20_000)

    # --- chat session memory (analytical context + pending clarification) ---
    chat_analytical_context_max_turns: int = Field(default=8, ge=1, le=50)
    chat_analytical_context_ttl_seconds: int = Field(default=1800, ge=60, le=86_400)
    chat_recent_turns_window: int = Field(default=6, ge=1, le=30)
    chat_router_enabled: bool = Field(default=True)
    # Scio is a business-data assistant. When False (default) open-domain general-knowledge
    # and programming questions get a short, polite decline instead of an LLM answer.
    chat_general_knowledge_enabled: bool = Field(default=False)
    chat_follow_up_guard_enabled: bool = Field(default=True)
    chat_general_max_completion_tokens: int = Field(default=120, ge=32, le=512)
    chat_classifier_max_completion_tokens: int = Field(default=200, ge=64, le=512)
    chat_classifier_model: str = ""
    chat_structured_classifier_enabled: bool = Field(default=False)
    chat_question_rewrites_enabled: bool = Field(default=True)

    # --- mongo / qdrant ----------------------------------------------------
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_database: str = "nql_insight"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr = SecretStr("")
    qdrant_vector_size: int = 384

    # --- embeddings / llm --------------------------------------------------
    embeddings_provider: Literal["hash", "sentence-transformers", "openai"] = "hash"
    embeddings_model: str = ""

    llm_api_key: SecretStr = SecretStr("")
    llm_base_url: str = "https://openai.generative.engine.capgemini.com/v1"
    llm_default_model: str = "openai.gpt-5.1"
    # TEMPORARY (local testing): ignore the admin-panel LLM choice saved in app_settings and
    # use LLM_DEFAULT_MODEL from the environment. Leave false in shared environments.
    llm_ignore_saved_setting: bool = False
    # TEMPORARY (local testing): false skips the weekly call/token limits for every user.
    # Usage is still recorded. Keep true in shared environments.
    llm_quota_enabled: bool = True
    llm_temperature: float = Field(default=0.2, ge=0.0, le=1.5)
    llm_max_completion_tokens: int = Field(default=600, ge=1)
    # Non-NLQ callers; NLQ uses nlq_llm_timeout_seconds.
    llm_timeout_seconds: int = Field(default=55, ge=1)
    llm_monthly_budget_usd: float = Field(default=50.0, ge=0.0)

    # Optional alias — some setups only export OPENAI_API_KEY.
    openai_api_key: SecretStr = SecretStr("")

    # Optional extra providers an admin can switch to in the Admin Center. Each speaks the
    # OpenAI chat-completions protocol; a provider without a key cannot be activated.
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_base_url: str = ""  # e.g. https://<resource>.openai.azure.com/openai/v1
    ollama_base_url: str = "http://localhost:11434/v1"
    # Providers / models / pricing; empty = bundled app/config/llm_catalog.py.
    llm_catalog_path: str = ""

    # --- rag ---------------------------------------------------------------
    # When false (default): legacy Knowledge Hub read/search and hash-based chat retrieval;
    # document upload/replace/reindex/delete return 403 rag_disabled.
    ask_me_rag_enabled: bool = Field(default=False)
    upload_max_bytes: int = Field(default=26_214_400, ge=1)
    upload_allowed_extensions: CsvList
    rag_chunk_max_chars: int = Field(default=1400, ge=200)
    rag_chunk_min_chars: int = Field(default=40, ge=1)
    rag_chunk_overlap_chars: int = Field(default=180, ge=0)
    rag_top_k: int = Field(default=6, ge=1, le=50)
    # Real embedding providers for the Traditional RAG path (never hash when RAG is on).
    # Retain the old spelling only to provide an actionable error for existing env files.
    # The local model loader has been removed; no Hugging Face download is supported.
    rag_embedding_provider: Literal["openai_compatible", "sentence_transformers"] = (
        "openai_compatible"
    )
    rag_embedding_model: str = ""
    # 0 = verify from the provider at runtime and pick a compatible Qdrant collection.
    rag_embedding_dimension: int = Field(default=0, ge=0)
    rag_embedding_base_url: str = ""
    rag_embedding_api_key: SecretStr = SecretStr("")
    rag_embedding_batch_size: int = Field(default=32, ge=1, le=256)
    rag_vector_backend: Literal["qdrant", "chroma"] = "qdrant"
    rag_chroma_path: str = ""
    rag_min_similarity: float = Field(default=0.25, ge=-1, le=1)
    rag_qdrant_collection_prefix: str = "askme_rag"
    # server = remote/local Qdrant HTTP (needs Docker/binary). local = embedded disk
    # store via qdrant-client (no Docker). memory = ephemeral embedded store.
    rag_qdrant_mode: Literal["server", "local", "memory"] = "server"
    # Used when rag_qdrant_mode=local. Empty → apps/api/data/qdrant_local
    rag_qdrant_path: str = ""
    rag_storage_backend: Literal["local", "azure_blob"] = "local"
    rag_storage_root: str = ""
    rag_retain_deleted_files: bool = True
    rag_worker_in_process: bool = True
    rag_worker_poll_seconds: float = Field(default=2.0, ge=0.5, le=60.0)
    rag_job_lease_seconds: int = Field(default=120, ge=30, le=3600)
    rag_job_max_attempts: int = Field(default=5, ge=1, le=20)
    rag_job_backoff_seconds: int = Field(default=15, ge=1, le=600)

    # --- web retrieval -----------------------------------------------------
    web_retrieval_enabled: bool = False
    web_retrieval_allowlist: CsvList
    web_retrieval_timeout_seconds: int = Field(default=8, ge=1, le=60)
    web_retrieval_max_bytes: int = Field(default=2_097_152, ge=1)

    @field_validator(
        "cors_allowed_origins",
        "trusted_hosts",
        "upload_allowed_extensions",
        "web_retrieval_allowlist",
        mode="before",
    )
    @classmethod
    def _parse_csv(cls, value: object) -> list[str]:
        return _split_csv(value)

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError(f"Unsupported log level: {value}")
        return level

    @model_validator(mode="after")
    def _enforce_production_hardening(self) -> Settings:
        # Prefer LLM_API_KEY; fall back to OPENAI_API_KEY. Strip accidental whitespace/quotes.
        primary = self.llm_api_key.get_secret_value().strip().strip('"').strip("'")
        fallback = self.openai_api_key.get_secret_value().strip().strip('"').strip("'")
        resolved = primary or fallback
        object.__setattr__(self, "llm_api_key", SecretStr(resolved))

        # Local convenience: accept the common local and test hosts used by browsers and
        # ASGI transport clients before the actual auth flow is reached.
        if self.environment is not Environment.PRODUCTION:
            origins = list(self.cors_allowed_origins)
            for origin in (
                "http://localhost:3000",
                "http://127.0.0.1:3000",
            ):
                if origin not in origins:
                    origins.append(origin)
            object.__setattr__(self, "cors_allowed_origins", origins)

            hosts = list(self.trusted_hosts)
            for host in ("localhost", "127.0.0.1", "0.0.0.0", "::1", "testserver"):  # noqa: S104
                if host not in hosts:
                    hosts.append(host)
            object.__setattr__(self, "trusted_hosts", hosts)

            # Browsers reject Domain=localhost, so a local session must remain host-only.
            if self.cookie_domain in {"localhost", "127.0.0.1", "::1"}:
                object.__setattr__(self, "cookie_domain", "")

        secret = self.jwt_secret_key.get_secret_value()

        if self.environment is Environment.PRODUCTION:
            problems: list[str] = []
            if self.auth_bypass:
                problems.append("AUTH_BYPASS must be false")
            if len(secret) < 32:
                problems.append("JWT_SECRET_KEY must be at least 32 characters")
            if not self.cookie_secure:
                problems.append("COOKIE_SECURE must be true")
            if not self.ssl_verify and not self.ssl_cert_file.strip():
                problems.append(
                    "SSL_VERIFY must be true or SSL_CERT_FILE must provide a trusted CA"
                )
            if not self.trusted_hosts or any("*" in host for host in self.trusted_hosts):
                problems.append("TRUSTED_HOSTS must list exact hostnames without wildcards")
            if not self.cors_allowed_origins:
                problems.append("CORS_ALLOWED_ORIGINS must list at least one origin")
            if "*" in self.cors_allowed_origins:
                problems.append("CORS_ALLOWED_ORIGINS must not contain '*'")
            if any(not origin.startswith("https://") for origin in self.cors_allowed_origins):
                problems.append("CORS_ALLOWED_ORIGINS must use HTTPS in production")
            if self.cookie_samesite == "none" and not self.cookie_secure:
                problems.append("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
            if problems:
                raise ValueError("Refusing to start in production: " + "; ".join(problems))
        elif len(secret) < 32:
            # Development convenience only. A restart invalidates existing tokens,
            # which is the correct behaviour for an unconfigured environment.
            object.__setattr__(self, "jwt_secret_key", SecretStr(secrets.token_urlsafe(64)))

        if self.db_pool_max_size < self.db_pool_min_size:
            raise ValueError("DB_POOL_MAX_SIZE must be >= DB_POOL_MIN_SIZE")

        return self

    @property
    def httpx_verify(self) -> bool | str:
        cert_file = self.ssl_cert_file.strip()
        if cert_file:
            return cert_file
        return self.ssl_verify

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def semantic_packs_dir(self) -> Path:
        return APP_ROOT / "semantic" / "packs"

    def analytics_database_url(self, industry: Industry) -> str:
        return {
            Industry.AUTOMOTIVE: self.automotive_database_url,
            Industry.INSURANCE: self.insurance_database_url,
        }[industry]

    def analytics_migrate_database_url(self, industry: Industry) -> str:
        return {
            Industry.AUTOMOTIVE: self.automotive_migrate_database_url,
            Industry.INSURANCE: self.insurance_migrate_database_url,
        }[industry]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton.

    Cached so that importing modules never re-read the environment, and so tests can
    clear the cache deliberately with ``get_settings.cache_clear()``.

    ``ASKDB_ENV_FILE`` selects an alternate dotenv (e.g. ``.env.hosted`` for Supabase)
    without replacing the local ``.env`` used for day-to-day Postgres.
    """
    override = os.environ.get("ASKDB_ENV_FILE", "").strip()
    if not override:
        return Settings()
    path = Path(override)
    if not path.is_absolute():
        path = REPO_ROOT / override
    if not path.is_file():
        raise FileNotFoundError(
            f"ASKDB_ENV_FILE={path} does not exist. Copy .env.hosted.example to .env.hosted."
        )
    return Settings(_env_file=path, _env_file_encoding="utf-8")


def database_host_label(url: str) -> str:
    """Safe log label: localhost vs Supabase, never includes the password."""
    raw = url.replace("postgresql+psycopg://", "postgresql://", 1)
    host = urlparse(raw).hostname or "unknown"
    if host in {"localhost", "127.0.0.1"}:
        return f"local ({host})"
    if "supabase" in host.lower():
        return f"hosted supabase ({host})"
    return f"remote ({host})"
