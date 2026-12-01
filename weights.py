"""Fetch and verify the public ONNX export once during setup."""
import hashlib
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("VMA_HOME", Path(__file__).resolve().parent / ".runtime")).resolve()
MODEL = HOME / "models" / "yolov8n.onnx"
URL = "https://huggingface.co/webml/yolov8n/resolve/main/onnx/yolov8n.onnx"
DIGEST = "190ba5f1e61411a001683e349d6b2cdb0804c0dc67a5e34cd8ff6fd00ee54b4d"


def verified(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == DIGEST


def prepare_model():
    if MODEL.is_file() and verified(MODEL):
        return
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=MODEL.parent, delete=False) as file:
        part = Path(file.name)
    try:
        print("Downloading the 12.8 MB YOLOv8n detector...")
        with urllib.request.urlopen(URL, timeout=90) as response, part.open("wb") as file:
            shutil.copyfileobj(response, file)
        if not verified(part):
            raise ValueError("The downloaded detector did not match the expected SHA-256.")
        part.replace(MODEL)
    finally:
        part.unlink(missing_ok=True)


if __name__ == "__main__":
    prepare_model()
