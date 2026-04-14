"""
Application configuration.

All settings are loaded from environment variables (or a .env file).
Pydantic-settings validates at startup so the app fails fast if a
required key is missing.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
    )

    openai_api_key: str
    deepgram_api_key: str
    port: int = 8000

    # LLM model for understanding caller intent and generating responses
    llm_model: str = "gpt-4o-mini"

    # TTS voice — "nova" is warm and natural; other options: alloy, echo, fable, onyx, shimmer
    tts_voice: str = "nova"
    tts_model: str = "tts-1-hd"

    # Deepgram STT settings
    deepgram_url: str = "wss://api.deepgram.com/v1/listen"


settings = Settings()
