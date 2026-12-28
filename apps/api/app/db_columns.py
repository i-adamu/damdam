"""Shared SQLModel column declarations. Migrations retain frozen definitions."""

from enum import Enum
from typing import Any

from sqlalchemy import Column
from sqlalchemy import Enum as SAEnum


def enum_column(
    enum_type: type[Enum], name: str, default: Enum | None = None
) -> Column[Any]:
    """Persist the public enum values and the matching PostgreSQL default."""
    return Column(
        SAEnum(
            enum_type,
            name=name,
            values_callable=lambda choices: [choice.value for choice in choices],
        ),
        nullable=False,
        server_default=None if default is None else default.value,
    )
