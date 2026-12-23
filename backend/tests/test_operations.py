import io
import pytest
from PIL import Image
from app.operations import InvalidImage, process_image


def image_bytes(fmt="PNG"):
    image = Image.new("RGB", (20, 10), "red")
    output = io.BytesIO()
    image.save(output, format=fmt)
    return output.getvalue()


def test_resize_preserves_aspect_ratio():
    result, ext, mime = process_image(image_bytes(), {"name": "resize", "width": 10})
    assert Image.open(io.BytesIO(result)).size == (10, 5)
    assert (ext, mime) == ("png", "image/png")


def test_png_to_jpeg_conversion():
    result, ext, mime = process_image(image_bytes(), {"name": "png_to_jpeg"})
    assert Image.open(io.BytesIO(result)).format == "JPEG"
    assert (ext, mime) == ("jpg", "image/jpeg")


def test_grayscale():
    result, _, _ = process_image(image_bytes(), {"name": "grayscale"})
    assert Image.open(io.BytesIO(result)).mode == "L"


@pytest.mark.parametrize(("fmt", "mode"), [
    ("PNG", "RGBA"), ("PNG", "LA"), ("PNG", "P"), ("WEBP", "RGBA"),
])
def test_grayscale_preserves_alpha(fmt, mode):
    alpha = [0, 128, 255]
    if mode == "P":
        source = Image.new("P", (3, 1))
        source.putpalette([230, 10, 20] * 3)
        source.putdata([0, 1, 2])
        source.info["transparency"] = bytes(alpha)
    else:
        source = Image.new("RGBA", (3, 1), (230, 10, 20, 255))
        mask = Image.new("L", source.size)
        mask.putdata(alpha)
        source.putalpha(mask)
        source = source.convert(mode)
    buffer = io.BytesIO()
    source.save(buffer, fmt)
    result, _, _ = process_image(buffer.getvalue(), {"name": "grayscale"})
    with Image.open(io.BytesIO(result)) as image:
        assert image.format == fmt
        rgba = image.convert("RGBA")
        assert list(rgba.getchannel("A").get_flattened_data()) == alpha
        assert all(max(r, g, b) - min(r, g, b) <= 2 for r, g, b, _ in rgba.get_flattened_data())


def test_invalid_operation_rejected():
    with pytest.raises(InvalidImage):
        process_image(image_bytes(), {"name": "bad"})

def test_rejects_oversized_pixel_dimensions(monkeypatch):
    monkeypatch.setattr("app.operations.Image.MAX_IMAGE_PIXELS", 100)
    with pytest.raises(InvalidImage, match="pixel processing limit"):
        process_image(image_bytes(), {"name": "grayscale"})
