from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    google_api_key: str =""
    tavily_api_key: str = ""

    base_model: str = "gemini-3.5-flash-lite"
    fallback_model: str = "gemini-3.5-flash-lite"
    langchain_project: str = "Production"
    langchain_tracing_v2: bool = True

    max_retries: int = 3
    log_level: str = "INFO"
    app_env: str = "development"

    jwt_secret: str = ""

@lru_cache
def get_settings() -> Settings:
    return Settings()
