import os
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from url_shortener.config import get_settings

engine = create_engine(
    os.environ.get('SHORTENER_DATABASE_URL') or get_settings().database.postgres.database_url,
    hide_parameters=True,
)


class Base(DeclarativeBase):
    """Base for the database models."""


class Tenant(Base):
    """Customer organisation and its assigned plan."""

    __tablename__ = 'tenants'
    __table_args__ = (CheckConstraint('max_links > 0', name='positive_link_limit'),)

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    plan: Mapped[str]
    max_links: Mapped[int]
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)


class Link(Base):
    """Short link owned by a single tenant."""

    __tablename__ = 'links'

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey('tenants.id'), index=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    target_url: Mapped[str]
    click_count: Mapped[int] = mapped_column(BigInteger, server_default='0')


def get_session() -> Iterator[Session]:
    """Give each request its own database session."""
    with Session(engine) as session:
        yield session


DbSession = Annotated[Session, Depends(get_session)]
