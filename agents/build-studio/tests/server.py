import os
import secrets
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

with tempfile.TemporaryDirectory() as test_folder:
    os.environ.update(
        SPEECH_FOLDER=test_folder, SPEECH_AI="none", STUDIO_LOCAL_RTMP="1"
    )
    from main import Coach, Studio

    coach = Coach(lambda *args: None)
    coach.start = lambda *args: None
    studio = Studio(coach, secrets.token_urlsafe(18), 0)
    print(studio.url, flush=True)
    try:
        sys.stdin.readline()
    finally:
        studio.shutdown()
