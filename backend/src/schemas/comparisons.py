from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.contract import Observation
from src.domain.shift import validate_bounds


class BandTableInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    boundaries: list[float] = Field(min_length=3, max_length=11)
    source_run_id: UUID | None = None

    def validated(self):
        return validate_bounds(self.boundaries)


class BookedInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    old_bin_counts: list[Annotated[int, Field(ge=0)]] = Field(min_length=1, max_length=10)


class ComparisonParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    bins: int = Field(5, ge=2, le=10)


class ComparisonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    table_id: UUID
    training_dataset_id: UUID
    booked: BookedInput
    parameters: ComparisonParameters = ComparisonParameters()


class LateReadingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    readings: list[Observation] = Field(min_length=1, max_length=1000)

    def unique(self):
        identifiers = [row.id for row in self.readings]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Each reading may only appear once per submission.")
        return [row.model_dump() for row in self.readings]
