"""Shared SQLAlchemy metadata for Agent Host."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all ORM models."""


metadata = Base.metadata
