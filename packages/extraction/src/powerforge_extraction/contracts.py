"""Validated persistence inputs. No HTTP, ORM, workers or provider SDKs."""

import json
from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

Identity = Annotated[str, Field(min_length=1, max_length=200)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WorkUnitInput(Contract):
    unit_key: Identity
    stage: Identity
    page_numbers: list[int] = Field(min_length=1, max_length=1000)
    input_artifact_ids: list[UUID] = Field(min_length=1, max_length=10000)
    attempt_number: int = Field(default=1, ge=1)
    retry_of_work_unit_id: UUID | None = None
    required: bool = True
    execution_metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def stable_inputs(self) -> "WorkUnitInput":
        if self.page_numbers != sorted(set(self.page_numbers)) or min(self.page_numbers) < 1:
            raise ValueError("Work units need distinct positive pages in ascending order")
        if len(set(self.input_artifact_ids)) != len(self.input_artifact_ids):
            raise ValueError("Duplicate work-unit input artifacts")
        if len(json.dumps(self.execution_metadata, allow_nan=False).encode()) > 16000:
            raise ValueError("Execution metadata exceeds 16 KB")
        return self
