from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Identifies the runtime context: development, staging, production.
    # Used for log levels, feature flags, and configuration validation.
    ENVIRONMENT: str = "development"

    DATABASE_URL: str | None = None
    DB_ECHO: bool = False

    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "InterviewForgeAI"

    # --- JWT Configuration ---------------------------------------------------
    # SECRET_KEY is used to sign JWT tokens. In production, this MUST be
    # a long, random, unguessable string loaded from the environment.
    # Generate one with: openssl rand -hex 32
    JWT_SECRET_KEY: str | None = None
    JWT_ALGORITHM: str = "HS256"

    # Token lifetime in minutes. 360 min is a reasonable default —
    # short enough to limit damage if stolen, long enough to not annoy users.
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 360

    # ── OpenAI Configuration ─────────────────────────────────────

    # API key for authenticating with OpenAI (or compatible provider).
    # Never commit this. Always load from environment.
    OPENAI_API_KEY: str | None = None

    # Which model to use. gpt-4o-mini is fast, cheap, and good enough for
    # most interview coaching tasks. Upgrade to gpt-4o for harder topics.
    OPENAI_MODEL: str = "gpt-4o-mini"

    # Used when the provider refuses a request to OPENAI_MODEL, for example at a
    # rate limit. Groq counts its limits per model, so a second one keeps the app going.
    OPENAI_FALLBACK_MODEL: str | None = None

    # Optional smaller model for easy reading tasks, such as listing skills.
    OPENAI_SIMPLE_MODEL: str | None = None

    # An AI call that takes longer than this is stopped.
    AI_TIMEOUT_SECONDS: float = 45

    # Maximum tokens the model can generate in its response.
    # This does NOT include prompt tokens — it's output-only.
    # 1024 is ~750 words, plenty for an interview question + explanation.
    OPENAI_MAX_TOKENS: int = 1024

    # Temperature controls randomness: 0.0 = deterministic, 1.0 = creative.
    # 0.7 is a sweet spot for interview coaching — structured but not robotic.
    OPENAI_TEMPERATURE: float = 0.7

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # US dollars per million tokens: (input, output). Used to estimate the cost of AI calls.
    # Prices change: check https://groq.com/pricing and https://openrouter.ai/models.
    # Override with JSON, for example AI_PRICES={"my-model": [0.1, 0.5]}
    AI_PRICES: dict[str, tuple[float, float]] = {
        "openai/gpt-oss-120b": (0.15, 0.60),
        "openai/gpt-oss-20b": (0.075, 0.30),
        "baai/bge-m3": (0.01, 0.0),
    }

    # A monitoring tool reads /metrics with "Authorization: Bearer <this>".
    # Without a token the page does not exist.
    METRICS_TOKEN: str | None = None

    # — Provider Configuration ——————————————————
    # Which LLM provider to use for streaming. Supported values:
    #   "openai"    → OpenAI or any OpenAI-compatible API (e.g. Groq)
    #   "anthropic" → Anthropic Claude (requires `anthropic` package)
    LLM_PROVIDER: str = "openai"

    # Optional Anthropic configuration. Only required when LLM_PROVIDER=anthropic.
    ANTHROPIC_API_KEY: str | None = None
    ANTHROPIC_MODEL: str = "claude-3-5-sonnet-20241022"

    # — Document Upload Configuration
    # Base directory for uploaded files. Each user gets a subdirectory.
    # TO_DO: REPLACE THIS WITH A MOUNTED VOLUME OR OBJECT STORAGE ADAPTER (S3/GCS).
    UPLOAD_DIR: str = "uploads"

    # Maximum file size in bytes. 10 MB is generous for resumes and JDs.
    # Anything larger is almost certainly not a resume.
    MAX_UPLOAD_SIZE_BYTES: int = 10 * 1024 * 1024  # 10 MB

    # -- Embedding Pipeline Configuration --
    EMBEDDING_MODEL: str = "baai/bge-m3"

    # Vector dimensions. Must match the model. Changing this requires
    # re-creating the vector column and re-embedding all chunks.
    EMBEDDING_DIMENSIONS: int = 1024

    # Pipeline version tag. Increment when you change chunking strategy,
    # overlap, preprocessing, or anything that changes what gets embedded
    # (even with the same model). Used to identify stale chunks.
    EMBEDDING_VERSION: str = "v2"

    # -- Chunking Parameters --
    # Target size for each chunk in characters. ~400 tokens is ~1600 chars.
    # Sweet spot for resumes/JDs: large enough for context, small enough
    # for precise retrieval.
    CHUNK_SIZE: int = 1600

    # Overlap between adjacent chunks in characters. ~10-15% of chunk size.
    # Preserves context at chunk boundaries.
    CHUNK_OVERLAP: int = 200

    # -- Embedding API Parameters --
    # Max chunks per API call. OpenAI supports up to 1024 inputs per batch.
    # 100 is conservative and avoids timeouts on large documents.
    EMBEDDING_BATCH_SIZE: int = 100

    # Max retries for transient embedding API failures.
    EMBEDDING_MAX_RETRIES: int = 3

    # -- OpenRouter Configuration --
    # API key for OpenRouter (embedding provider).
    # OpenRouter provides access to multiple embedding models through a
    # single API.
    OPENROUTER_API_KEY: str | None = None

    # OpenRouter base URL for embeddings.
    OPENROUTER_BASE_URL: str | None = None

    # -- Redis Configuration --
    # Redis serves two roles in this application:
    #   1. Job queue broker (ARQ) — uses REDIS_DB
    #   2. Application cache/rate-limit/locks — uses REDIS_CACHE_DB
    # Separate databases prevent ARQ keys from colliding with app keys.
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    REDIS_CACHE_DB: int = 1
    REDIS_MAX_CONNECTIONS: int = 20

    # -- Rate Limiting Configuration --
    # Per-user chat/LLM rate limit
    RATE_LIMIT_CHAT_MAX: int = 20
    RATE_LIMIT_CHAT_WINDOW: int = 60
    # Per-user embedding rate limit
    RATE_LIMIT_EMBED_MAX: int = 5
    RATE_LIMIT_EMBED_WINDOW: int = 60
    # Per-IP auth rate limit (login, register)
    RATE_LIMIT_AUTH_MAX: int = 10
    RATE_LIMIT_AUTH_WINDOW: int = 60


settings = Settings()
