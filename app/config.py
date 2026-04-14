"""
Application settings loaded from environment variables / .env file.
Validates at startup — fails fast if required keys are missing.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    openai_api_key: str
    deepgram_api_key: str
    port: int = 8000

    llm_model: str = "gpt-4o-mini"
    tts_voice: str = "nova"
    tts_model: str = "tts-1-hd"

    deepgram_url: str = "wss://api.deepgram.com/v1/listen"


settings = Settings()
