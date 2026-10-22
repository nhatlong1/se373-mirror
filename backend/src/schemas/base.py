"""Base Pydantic schema with project-wide configurations."""

from pydantic import BaseModel, ConfigDict


class BaseSchema(BaseModel):
    """Base schema enforcing whitespace stripping and forbidding extra fields."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        populate_by_name=True,
        extra="forbid",
    )
