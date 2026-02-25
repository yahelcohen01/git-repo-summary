from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # LLM Configuration
    nebius_api_key: str | None = None
    openai_api_key: str | None = None
    llm_api_base_url: str | None = None
    llm_model: str = "meta-llama/Llama-3.3-70B-Instruct"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 2000

    # GitHub Configuration
    github_token: str | None = None

    # Context Budget
    max_context_tokens: int = 12000
    max_file_size_bytes: int = 100_000
    max_files_to_fetch: int = 15

    # Server
    request_timeout: int = 60

    @property
    def effective_api_key(self) -> str:
        if self.nebius_api_key:
            return self.nebius_api_key
        if self.openai_api_key:
            return self.openai_api_key
        raise ValueError("No LLM API key configured. Set NEBIUS_API_KEY or OPENAI_API_KEY.")

    @property
    def effective_base_url(self) -> str:
        if self.llm_api_base_url:
            return self.llm_api_base_url
        if self.nebius_api_key:
            return "https://api.studio.nebius.ai/v1"
        if self.openai_api_key:
            return "https://api.openai.com/v1"
        return "https://api.studio.nebius.ai/v1"

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
