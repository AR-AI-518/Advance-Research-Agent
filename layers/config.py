from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    google_api_key: str = "AQ.Ab8RN6LpWRB_QDYV4UznfT7IDHBvWF7l7dbr9mOVpvZHet9hDA"
    openai_api_key: str = ""   
    tavily_api_key: str = "tvly-ExR8B-fbL8vfwom6S7xEInnNHebu4YZsYqIrn8vjkA3SqsjU"

    base_model: str = "gemini-3.5-flash-lite"
    fallback_model: str = "gemini-3.5-flash-lite"

    jwt_secret: str = "F4QkRVtBDYA0hIRmolQPKVeZpk5P7B6jPhy4WaV2IPMgGuUp1u_gohjyG_XYuOzt"
    jwt_minutes: int = 60      
    max_retries: int = 3
    log_level: str = "INFO"
    app_env: str = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
