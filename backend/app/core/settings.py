"""应用配置层。

分层原则：
- 基础设施连接信息（MySQL / Milvus / Redis / LLM 凭据）走环境变量与 .env。
- RAG 行为配置（分块、检索、重排、生成参数）走 config/task_spec.yaml，由 TaskSpec 校验。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SecretStr,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.schemas.task_spec import TaskSpec

BASE_DIR = Path(__file__).resolve().parents[3]


class _Section(BaseModel):
    model_config = ConfigDict(extra="ignore")


class MySQLSettings(_Section):
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: SecretStr = SecretStr("12345678")
    database: str = "agentic_rag"
    pool_size: int = 10
    pool_recycle: int = 3600

    @property
    def dsn(self) -> str:
        pwd = self.password.get_secret_value()
        return (
            f"mysql+pymysql://{self.user}:{pwd}@{self.host}:{self.port}"
            f"/{self.database}?charset=utf8mb4"
        )


class MilvusSettings(_Section):
    host: str = "127.0.0.1"
    port: int = 19530
    database: str = "agentic_rag"
    collection_prefix: str = "kb_chunks"
    timeout_s: int = 10

    @property
    def uri(self) -> str:
        return f"http://{self.host}:{self.port}"


class RedisSettings(_Section):
    host: str = "127.0.0.1"
    port: int = 6379
    db: int = 0
    password: SecretStr | None = None

    @property
    def url(self) -> str:
        auth = ""
        if self.password is not None:
            auth = f":{self.password.get_secret_value()}@"
        return f"redis://{auth}{self.host}:{self.port}/{self.db}"


class LLMSettings(_Section):
    provider: str = "dashscope"
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: SecretStr | None = None
    connect_timeout_s: int = 10

    # 限流退避：SDK 自带的 max_retries 没有指数退避，撞上 429 只会立刻重试一次。
    # 免费额度下连续提问必撞，实测表现为「这一问莫名慢了好几秒」。
    retry_attempts: int = 3
    retry_backoff_s: float = 2.0

    # 多模态 Caption：视觉模型与开关
    vision_model: str = "qwen3-vl-plus"
    multimodal_enabled: bool = True

    @property
    def configured(self) -> bool:
        return self.api_key is not None and bool(self.api_key.get_secret_value())


class SecuritySettings(_Section):
    jwt_secret: SecretStr = SecretStr("change-me-in-env")
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 720
    captcha_ttl_s: int = 120
    captcha_length: int = 4
    login_max_fail: int = 5
    login_lock_seconds: int = 60


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )

    env: str = "dev"
    debug: bool = False
    log_level: str = "INFO"
    log_dir: Path = BASE_DIR / "logs"

    upload_dir: Path = BASE_DIR / "data" / "raw"
    max_upload_mb: int = 200

    models_dir: Path = BASE_DIR / "models"
    warmup_models: bool = False

    task_spec_path: Path = BASE_DIR / "config" / "task_spec.yaml"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    mysql: MySQLSettings = Field(default_factory=MySQLSettings)
    milvus: MilvusSettings = Field(default_factory=MilvusSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)

    _spec_cache: TaskSpec | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _fill_llm_key(self) -> AppSettings:
        """LLM__API_KEY 未显式配置时，回退读取系统环境变量 DASHSCOPE_API_KEY。"""
        if self.llm.api_key is None:
            fallback = os.getenv("DASHSCOPE_API_KEY")
            if fallback:
                self.llm.api_key = SecretStr(fallback)
        return self

    @property
    def spec(self) -> TaskSpec:
        """懒加载任务描述文件，首次访问触发校验。"""
        if self._spec_cache is None:
            self._spec_cache = TaskSpec.load(self.task_spec_path)
        return self._spec_cache

    @property
    def generator(self):  # noqa: ANN201 - 返回 TaskSpec.generator，避免循环引用
        return self.spec.generator

    @property
    def collection_name(self) -> str:
        return f"{self.milvus.collection_prefix}_v1"


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    return AppSettings()


settings = get_settings()
