import io

import pytest
from PIL import Image

from app.operations import InvalidImage
from app.product_processing import process_product, verified_product_format
from app.product_specs import CreatorStudio, SmartCompress, SmartFit, Workflow
from pydantic import ValidationError


def sample():
    data = io.BytesIO()
    Image.effect_noise((160, 96), 90).convert("RGB").save(data, "PNG")
    return data.getvalue()


@pytest.fixture(scope="module")
def high_resolution_jpeg():
    image = Image.new("RGB", (6000, 4000), "red")
    image.paste("blue", (0, 0, 3000, 4000))
    exif = Image.Exif()
    exif[274] = 6
    baseline, progressive = io.BytesIO(), io.BytesIO()
    image.save(baseline, "JPEG", exif=exif)
    image.save(progressive, "JPEG", progressive=True)
    return baseline.getvalue(), progressive.getvalue()


@pytest.mark.parametrize("fmt", ["jpeg", "png", "webp"])
def test_large_jpeg_contain_preserves_exif_and_aspect(high_resolution_jpeg, fmt, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 12_000_000)
    options = SmartFit(name="smart_fit", width=900, height=900, format=fmt, target_bytes=500_000).model_dump()
    data, _, _, metadata = process_product(high_resolution_jpeg[0], options)
    with Image.open(io.BytesIO(data)) as result:
        assert result.format == fmt.upper()
        assert result.size == (600, 900)
        assert result.getpixel((300, 100))[2] > 220
        assert result.getpixel((300, 800))[0] > 220
        assert result.getexif().get(274) is None
    assert metadata["bytes"] == len(data) <= 500_000


def test_large_source_validation_uses_only_bounded_contain(high_resolution_jpeg):
    options = SmartFit(name="smart_fit", width=800, height=800).model_dump()
    baseline, progressive = high_resolution_jpeg
    assert verified_product_format(io.BytesIO(baseline), options) == "JPEG"
    for source, parameters, message in [
        (progressive, options, "non-progressive"),
        (baseline, {**options, "width": 5000, "height": 5000}, "smaller output"),
        (baseline, {**options, "fit": "crop"}, "safely sized|pixel processing limit"),
        (baseline, {"name": "creator_studio"}, "safely sized|pixel processing limit"),
        (b"\xff\xd8\xff\xd9", options, "not a valid JPEG"),
    ]:
        with pytest.raises(InvalidImage, match=message):
            verified_product_format(io.BytesIO(source), parameters)


@pytest.mark.parametrize("fmt", ["jpeg", "png", "webp"])
def test_smart_fit_formats_and_dimensions(fmt):
    options = SmartFit(name="smart_fit", width=80, height=60, format=fmt).model_dump()
    data, _, mime, result = process_product(sample(), options)
    assert result == {"bytes": len(data), "format": fmt, "width": 80, "height": 48,
                      "quality": None if fmt == "png" else 90}
    assert mime == f"image/{fmt}"


def test_smart_compress_quality_and_size():
    original = sample()
    high = SmartCompress(name="smart_compress", quality=95).model_dump()
    low = SmartCompress(name="smart_compress", quality=35).model_dump()
    _, _, _, high_result = process_product(original, high)
    _, _, _, low_result = process_product(original, low)
    assert high_result["quality"] == 95
    assert low_result["bytes"] < high_result["bytes"]
    _, _, _, targeted = process_product(original, {
        **high, "min_quality": 35, "target_bytes": low_result["bytes"],
    })
    assert targeted["bytes"] <= low_result["bytes"]
    with pytest.raises(InvalidImage, match="mandatory container structure"):
        process_product(original, {**high, "target_bytes": 1})
    with pytest.raises(InvalidImage, match="Could not meet"):
        process_product(original, {**high, "format": "png", "target_bytes": 1})
    with pytest.raises(InvalidImage, match="bounded encoder search.*Other encodings may fit"):
        process_product(original, {**high, "target_bytes": 100})


def test_workflow_applies_steps_in_order():
    steps = [{"name": "png_to_jpeg"}, {"name": "jpeg_to_png"}, {"name": "grayscale"},
             {"name": "resize", "width": 40}]
    options = Workflow(name="workflow", steps=steps).model_dump(exclude_none=True)
    result, _, _, metadata = process_product(sample(), options)
    with Image.open(io.BytesIO(result)) as image:
        assert image.mode == "L"
    assert (metadata["format"], metadata["width"], metadata["height"]) == ("png", 40, 24)
    with pytest.raises(InvalidImage, match="requires a JPEG"):
        process_product(sample(), {**options, "steps": list(reversed(steps))})


@pytest.mark.parametrize("fit", ["pad", "crop"])
def test_smart_fit_exact_dimensions(fit):
    spec = SmartFit(name="smart_fit", width=90, height=90, fit=fit, format="png")
    data, _, _, result = process_product(sample(), spec.model_dump())
    assert (result["width"], result["height"]) == (90, 90)
    if fit == "pad":
        with Image.open(io.BytesIO(data)) as image:
            assert image.getpixel((0, 0))[3] == 0
    else:
        with pytest.raises(InvalidImage, match="upscaling"):
            process_product(sample(), {**spec.model_dump(), "height": 100})


@pytest.mark.parametrize("mode", ["LA", "RGBA"])
@pytest.mark.parametrize("fmt", ["png", "webp"])
@pytest.mark.parametrize("fit", ["contain", "pad", "crop"])
def test_smart_fit_retains_transparency(mode, fmt, fit):
    source = io.BytesIO()
    image = Image.new("LA", (24, 16), (80, 0))
    image.paste((180, 128), (7, 5, 17, 11))
    image.convert(mode).save(source, "PNG")
    options = SmartFit(name="smart_fit", width=16, height=12, format=fmt, fit=fit).model_dump()
    result, _, _, metadata = process_product(source.getvalue(), options)
    with Image.open(io.BytesIO(result)) as decoded:
        assert decoded.format == fmt.upper()
        assert decoded.size == ((16, 11) if fit == "contain" else (16, 12))
        alpha = decoded.convert("RGBA").getchannel("A")
        assert alpha.getpixel((0, 0)) == 0
        assert 100 <= alpha.getpixel((8, 5)) <= 160
    assert metadata["bytes"] == len(result)


def test_workflow_preserves_alpha_until_jpeg_conversion():
    source = io.BytesIO()
    Image.new("RGBA", (16, 8), (200, 20, 50, 128)).save(source, "PNG")
    stages = [{"name": "grayscale"}, {"name": "resize", "width": 8}]
    for suffix, mode in [([], "LA"), ([{"name": "png_to_jpeg"}], "RGB")]:
        options = Workflow(name="workflow", steps=stages + suffix).model_dump(exclude_none=True)
        data, _, _, metadata = process_product(source.getvalue(), options)
        with Image.open(io.BytesIO(data)) as image:
            assert image.mode == mode and image.size == (8, 4)
            if mode == "LA":
                assert image.getchannel("A").getextrema() == (128, 128)
        assert metadata["bytes"] == len(data)


@pytest.mark.parametrize(("field", "value", "valid"), [
    ("width", 0, False), ("width", 1, True), ("width", 5000, True), ("width", 5001, False),
    ("quality", 9, False), ("quality", 10, True), ("quality", 95, True), ("quality", 96, False),
    ("target_bytes", 0, False), ("target_bytes", 1, True),
    ("target_bytes", 12 * 1024 * 1024, True), ("target_bytes", 12 * 1024 * 1024 + 1, False),
])
def test_smart_fit_validation_boundaries(field, value, valid):
    payload = {"name": "smart_fit", "width": 40, "height": 30, field: value}
    if valid:
        assert getattr(SmartFit.model_validate(payload), field) == value
    else:
        with pytest.raises(ValidationError):
            SmartFit.model_validate(payload)


@pytest.mark.parametrize(("count", "valid"), [(0, False), (1, True), (4, True), (5, False)])
def test_creator_output_count_boundaries(count, valid):
    payload = {"name": "creator_studio", "presets": [
        {"label": f"Output {i}", "width": 16, "height": 8} for i in range(count)
    ]}
    if valid:
        assert len(CreatorStudio.model_validate(payload).presets) == count
    else:
        with pytest.raises(ValidationError):
            CreatorStudio.model_validate(payload)
