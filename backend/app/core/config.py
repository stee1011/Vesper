from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    nvidia_api_key: str = ""
    nvidia_api_url: str = "https://integrate.api.nvidia.com/v1/chat/completions"
    nvidia_model: str = "thinkingmachines/inkling-2-mini"
    minimax_model: str = "minimaxai/minimax-m3.1-flash"
    premium_model: str = "stepfun-ai/step-5-preview"
    premium_access_code: str = ""
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 10080
    database_url: str = "sqlite:///./vesper.db"
    cors_origins: str = "http://localhost:5173"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
