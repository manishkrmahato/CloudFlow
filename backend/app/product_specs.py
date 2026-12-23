from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .schemas import OperationSpec

ADVANCED = {"smart_fit", "smart_compress", "creator_studio", "workflow"}
FORMATS = Literal["jpeg", "png", "webp"]
MAX_OUTPUT_BYTES = 12 * 1024 * 1024
MAX_ADVANCED_PIXELS = 8_000_000


class FitSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    width: int | None = Field(default=None, ge=1, le=5000)
    height: int | None = Field(default=None, ge=1, le=5000)
    format: FORMATS = "jpeg"
    fit: Literal["contain", "pad", "crop"] = "contain"
    quality: int = Field(default=90, ge=10, le=95)
    min_quality: int = Field(default=50, ge=10, le=95)
    target_bytes: int | None = Field(default=None, ge=1, le=MAX_OUTPUT_BYTES)

    @model_validator(mode="after")
    def check_quality(self):
        if self.target_bytes is not None and self.format != "png" and self.min_quality > self.quality:
            raise ValueError("min_quality must not exceed quality in target-size mode")
        if self.fit != "contain":
            if self.width is None or self.height is None:
                raise ValueError("Exact fit requires width and height")
            if self.width * self.height > MAX_ADVANCED_PIXELS:
                raise ValueError("Exact output dimensions exceed the 8 megapixel limit")
        return self


class SmartFit(FitSpec):
    name: Literal["smart_fit"]
    width: int = Field(ge=1, le=5000)
    height: int = Field(ge=1, le=5000)


class SmartCompress(FitSpec):
    name: Literal["smart_compress"]
    width: None = None
    height: None = None
    fit: Literal["contain"] = "contain"


class Preset(FitSpec):
    label: str = Field(min_length=1, max_length=60)
    width: int = Field(ge=1, le=5000)
    height: int = Field(ge=1, le=5000)


class CreatorStudio(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["creator_studio"]
    presets: list[Preset] = Field(min_length=1, max_length=4)


class Step(OperationSpec):
    model_config = ConfigDict(extra="forbid")
    name: Literal["resize", "compress", "jpeg_to_png", "png_to_jpeg", "grayscale"]

    @model_validator(mode="after")
    def check_step(self):
        if self.name == "resize" and self.width is None and self.height is None:
            raise ValueError("Resize requires width or height")
        if self.name != "resize" and (self.width is not None or self.height is not None):
            raise ValueError("Only resize supports dimensions")
        if self.name != "compress" and self.quality is not None:
            raise ValueError("Only compress supports quality")
        return self


class Workflow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["workflow"]
    steps: list[Step] = Field(min_length=1, max_length=4)


PRODUCT_SPECS = {
    "smart_fit": SmartFit,
    "smart_compress": SmartCompress,
    "creator_studio": CreatorStudio,
    "workflow": Workflow,
}
