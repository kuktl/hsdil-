"""Real images for upload tests: the server checks photos for a face, blur and light, and ID
cards for sharpness and the holder's photo, so fake bytes are no longer accepted.

Set IMAGE_CHECKS=1 when the server has OpenCV (the Docker image always does) to also test that
blurry or person-less photos are refused; on a dev machine without OpenCV those checks are off.
"""

import os
from pathlib import Path

_DIR = Path(__file__).parent / "fixtures"

FACE = (_DIR / "face.jpg").read_bytes()  # one clear face (a generated sample person)
FACE_BLURRY = (_DIR / "face-blurry.jpg").read_bytes()
NO_PERSON = (_DIR / "no-person.jpg").read_bytes()
ID_FRONT = (_DIR / "id-front.jpg").read_bytes()  # a made-up card with a photo, not a real ID
ID_BACK = (_DIR / "id-back.jpg").read_bytes()
VALID_AADHAAR = "4991 1866 5246"  # passes the check digit; a well-known test number, not a person's

CHECKS_ON = os.environ.get("IMAGE_CHECKS") == "1"


def face(extra: int = 0) -> bytes:
    """The sample face, made unique with trailing bytes that JPEG readers ignore."""
    return FACE + os.urandom(extra)
