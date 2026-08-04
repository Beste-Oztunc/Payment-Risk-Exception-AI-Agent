from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


_KEY_PLACEHOLDERS = {
    "",
    "paste_your_api_key_here",
    "paste-your-api-key-here",
    "your_api_key_here",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_path: str = "data/decisioning.db"

    # Stripe Mock accepts a test-shaped key; no real Stripe credential is needed.
    stripe_api_key: str = "sk_test_123"
    stripe_api_base: str = "http://stripe-mock:12111"

    # Standalone MCP server used by the LLM agent.
    mcp_server_url: str = "http://mcp-server:8000/mcp"
    mcp_timeout_seconds: float = 20.0

    # Real LLM configuration. The client uses the OpenAI Responses API format.
    # Change base_url/model if your provider offers a compatible Responses endpoint.
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-5-mini"
    llm_timeout_seconds: float = 60.0
    llm_max_tool_rounds: int = 5

    def llm_is_configured(self) -> bool:
        return self.llm_api_key.strip().lower() not in _KEY_PLACEHOLDERS


@lru_cache
def get_settings() -> Settings:
    return Settings()
