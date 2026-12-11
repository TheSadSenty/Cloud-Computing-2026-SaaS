from functools import lru_cache

from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class PostgresConfig(BaseModel):
    """PostgreSQL connection settings."""

    host: str
    port: int
    dbname: str
    user: str
    password: SecretStr

    @property
    def database_url(self) -> URL:
        """Build the SQLAlchemy URL from the connection settings."""
        return URL.create(
            'postgresql+psycopg',
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.dbname,
        )


class DatabaseConfig(BaseModel):
    """Database configuration tree."""

    postgres: PostgresConfig


class Config(BaseSettings):
    """Runtime configuration."""

    database: DatabaseConfig

    model_config = SettingsConfigDict(
        env_prefix='SHORTENER_',
        env_nested_delimiter='__',
        env_ignore_empty=True,
        case_sensitive=False,
        validate_default=True,
        extra='ignore',
        env_file='.env',
        env_file_encoding='utf-8',
        frozen=True,
        hide_input_in_errors=True,
    )


@lru_cache(maxsize=1)
def get_settings() -> Config:
    """Load and cache application settings."""
    return Config()  # type: ignore[call-arg]  # BaseSettings supplies fields from the environment.
