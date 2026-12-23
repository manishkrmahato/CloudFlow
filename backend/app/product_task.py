import json
import sys

from .operations import InvalidImage
from .product_processing import process_product


if __name__ == "__main__":
    try:
        data, extension, mime, metadata = process_product(sys.stdin.buffer.read(), json.loads(sys.argv[1]))
    except InvalidImage as exc:
        sys.stdout.buffer.write(json.dumps({"error": str(exc)}).encode() + b"\n")
    except OSError:
        sys.stdout.buffer.write(b'{"error":"The image could not be decoded or encoded"}\n')
    else:
        header = json.dumps({"extension": extension, "mime": mime, "metadata": metadata}).encode()
        sys.stdout.buffer.write(header + b"\n")
        sys.stdout.buffer.write(data)
