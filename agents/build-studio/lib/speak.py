import sys
import hashlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import soundfile as sf
from kokoro_onnx import Kokoro
from net import open_url

SOURCE = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
)
CACHE = Path.home() / ".cache" / "speech-coach"
FILES = {
    "kokoro-v1.0.int8.onnx": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
    return value.hexdigest()


def fetch(name, expected):
    target = CACHE / name
    if target.is_file() and digest(target) == expected:
        return target
    CACHE.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    with open_url(SOURCE + name) as response, part.open("wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
    if digest(part) != expected:
        raise OSError("Voice model checksum mismatch")
    part.replace(target)
    return target


model, voices = [fetch(name, checksum) for name, checksum in FILES.items()]
text = Path(sys.argv[1]).read_text(encoding="utf-8")
audio, rate = Kokoro(str(model), str(voices)).create(
    text, voice=sys.argv[2], speed=0.95, lang="en-us"
)
sf.write(sys.argv[3], audio, rate)
