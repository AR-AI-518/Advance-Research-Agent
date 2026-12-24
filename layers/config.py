from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    google_api_key: str =
    openai_api_key: str = ""   
    tavily_api_key: str = "tvly-ExR8B-fbL8vfwom6S7xEInnNHebu4YZsYqIrn8vjkA3SqsjU"

    base_model: str = "gemini-3.5-flash-lite"
    fallback_model: str = "gemini-3.5-flash-lite"

    jwt_secret: str = 
    jwt_minutes: int = 60      
    max_retries: int = 3
    log_level: str = "INFO"
    app_env: str = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
