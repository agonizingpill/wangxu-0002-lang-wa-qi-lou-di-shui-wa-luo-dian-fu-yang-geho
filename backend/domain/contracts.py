"""Units and input ranges shared by the rig log and the street fitting record."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing import Annotated

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{1,31}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=90)]
SourceFile = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{2,79}\.csv$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class TileProfile(Input):
    code: Code
    revision: int = Field(ge=1, le=99)
    lip_style: Literal["channel", "hook", "flat"]
    width_mm: int = Field(ge=60, le=450)
    supplier: Label


class Weather(Input):
    slope_deg: float = Field(ge=3, le=40)
    rain_mm_h: float = Field(ge=3, le=180)
    crosswind_m_s: float = Field(ge=-12, le=12)


class RainTrial(Weather):
    rig_session: Code
    tray_file: SourceFile
    reading_no: int = Field(ge=1, le=1000)
    measured_on: date
    landing_mm: float = Field(ge=0, le=2000)


class ArcadeSpan(Input):
    span_code: Code
    site_name: Label
    lip_projection_mm: int = Field(ge=50, le=4000)
    pedestrian_line_mm: int = Field(ge=75, le=6000)
    clearance_mm: int = Field(ge=10, le=500)

    @model_validator(mode="after")
    def require_dry_strip(self):
        if self.pedestrian_line_mm <= self.lip_projection_mm + self.clearance_mm:
            raise ValueError("Eave projects beyond the usable dry strip")
        return self


class SpanCandidate(Weather):
    calibration_id: int = Field(gt=0)


class FieldReading(Input):
    field_ticket: Code
    measured_from_wall_mm: float = Field(ge=0, le=6000)
    rain_mm_h: float = Field(ge=3, le=180)
    crosswind_m_s: float = Field(ge=-12, le=12)
