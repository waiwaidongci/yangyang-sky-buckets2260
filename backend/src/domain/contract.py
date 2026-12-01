"""Input contract for 温室补光光照分箱."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-sky-buckets'
TITLE = '温室补光光照分箱'
METHOD = '经验分位点离散化'
TEAM = '竹丘育苗场补光试验区'
WORKFLOW = '现场光照长尾导致等宽档大量空置。用历史采样拟合分档，再对当班采样检验占用率。'
COMPARISON = '早晚班共用一套档表：早班训练样本拟合档界，晚班留出样本只剩旧档笔数；旧档跨界时按所有可能拆法验算两班各档占比，达标才签发。'
DOWNSTREAM = '向补光试验交接可复用边界和越界清单。'
RESOURCE = 'lux-bursts'
SAMPLE_FILE = 'bench-lux-f12.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    light_umol: float = Field(ge=0, le=2700)
    shade_pct: float = Field(ge=0, le=100)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    bins: int = Field(5, ge=2, le=10)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
