from urllib.parse import urlsplit, urlunsplit

from pydantic_settings import BaseSettings, SettingsConfigDict


LOCALHOST_ORIGIN_HOSTS = {"localhost", "127.0.0.1", "::1"}


def expand_cors_origins(configured_origins: str) -> set[str]:
    origins = {origin.strip() for origin in configured_origins.split(",") if origin.strip()}
    for origin in tuple(origins):
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError:
            continue
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname not in LOCALHOST_ORIGIN_HOSTS
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            continue
        port_suffix = f":{port}" if port is not None else ""
        for host in LOCALHOST_ORIGIN_HOSTS:
            authority = f"[{host}]" if ":" in host else host
            origins.add(urlunsplit((parsed.scheme, f"{authority}{port_suffix}", "", "", "")))
    return origins


class Settings(BaseSettings):
    nvidia_api_key: str = ""
    nvidia_api_url: str = "https://integrate.api.nvidia.com/v1/chat/completions"
    nvidia_model: str = "thinkingmachines/inkling-2-mini"
    gemini_api_key: str = ""
    gemini_api_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_api_key: str = ""
    groq_api_url: str = "https://api.groq.com/openai/v1/chat/completions"
    groq_model: str = "openai/gpt-oss-120b"
    nemotron_api_key: str = ""
    nemotron_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    minimax_model: str = "minimaxai/minimax-m3.1-flash"
    premium_model: str = "stepfun-ai/step-5-preview"
    premium_access_code: str = ""
    developer_email: str = ""
    model_key_encryption_key: str = ""
    browser_credential_encryption_key: str = ""
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 10080
    database_url: str = "sqlite:///./vesper.db"
    cors_origins: str = "http://localhost:5173"
    python_kernel_image: str = "vesper-python-kernel:latest"
    python_kernel_backend_container: str = ""
    python_session_idle_minutes: int = 120
    python_max_sessions: int = 8
    browser_worker_url: str = "http://browser-worker:8765"
    browser_worker_token: str = ""
    browser_session_idle_minutes: int = 60
    browser_max_sessions: int = 4
    document_worker_url: str = "http://document-worker:8766"
    document_worker_token: str = "local-development-document-worker"
    document_storage_dir: str = "./data/documents"
    gis_worker_url: str = "http://gis-worker:8767"
    gis_worker_token: str = "local-development-gis-worker"
    drizby_mcp_internal_url: str = "http://127.0.0.1:3461"
    drizby_mcp_public_url: str = "http://localhost:3461"
    drizby_oauth_redirect_uri: str = "http://localhost:5173/api/drizby/oauth/callback"
    drizby_vesper_url: str = "http://localhost:5173"
    share_conversations_across_users: bool = False

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
