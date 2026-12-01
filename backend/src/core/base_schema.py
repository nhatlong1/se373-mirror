"""Base Pydantic schema with project-wide configurations.

This module is a leaf: it imports only Pydantic, so both `core.config` and the `schemas`
package can depend on it without creating an import cycle.
"""

from pydantic import BaseModel, ConfigDict


class BaseSchema(BaseModel):
    """Base schema enforcing whitespace stripping and forbidding extra fields."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        populate_by_name=True,
        extra="forbid",
    )
