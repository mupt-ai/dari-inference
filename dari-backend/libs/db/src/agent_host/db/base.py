"""Shared SQLAlchemy metadata for the Dari backend."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all ORM models."""


metadata = Base.metadata
