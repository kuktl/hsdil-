"""Quality checks for uploaded profile photos and ID cards, without AI.

OpenCV finds faces (the YuNet model in models/, MIT licence, from opencv_zoo) and measures
sharpness and brightness. It can tell "no person", "two people", "too far", "blurry" and
"too dark"; it can't tell whether a card is genuine or what gender a person is, so admins
still look at ID proofs and report odd photos.
"""

import threading
from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.logger import log

_MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"
_MAX_SIDE = 1024  # images are shrunk to this before checking; faces stay big enough to find
_lock = threading.Lock()


class ImageProblem(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class Face:
    x: float
    y: float
    w: float
    h: float
    score: float


_warned = False


def _ready() -> bool:
    """OpenCV must load in production. On a development machine that blocks it (Windows Smart
    App Control blocks numpy's DLLs on some laptops), the checks are skipped with a warning."""
    global _warned
    try:
        import cv2  # noqa: F401

        return True
    except ImportError:
        if settings.ENVIRONMENT != "development":
            raise
        if not _warned:
            log.warn("PHOTOS", "OpenCV isn't available here, so photo and ID checks are skipped")
            _warned = True
        return False


def _decode(data: bytes):
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)  # applies the EXIF rotation
    if img is None:
        raise ImageProblem("We couldn't open this photo. Please choose a JPEG or PNG photo.")
    h, w = img.shape[:2]
    scale = _MAX_SIDE / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return img, min(h, w)


def _faces(img, threshold: float) -> list[Face]:
    import cv2

    h, w = img.shape[:2]
    with _lock:  # the detector isn't thread-safe; one at a time is fast enough (~20 ms)
        detector = cv2.FaceDetectorYN.create(str(_MODEL), "", (w, h), threshold, 0.3, 50)
        _, found = detector.detect(img)
    if found is None:
        return []
    faces = [Face(*(float(v) for v in f[:4]), score=float(f[-1])) for f in found]
    return sorted(faces, key=lambda f: f.w * f.h, reverse=True)


def _sharpness(gray) -> float:
    import cv2

    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _gray(img, box: Face | None = None, width: int | None = None):
    import cv2

    if box is not None:
        pad_w, pad_h = box.w * 0.1, box.h * 0.1
        x0, y0 = max(int(box.x - pad_w), 0), max(int(box.y - pad_h), 0)
        img = img[y0 : int(box.y + box.h + pad_h), x0 : int(box.x + box.w + pad_w)]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if width:
        height = max(round(gray.shape[0] * width / gray.shape[1]), 1)
        gray = cv2.resize(gray, (width, height), interpolation=cv2.INTER_AREA)
    return gray


# Sharpness of the face, measured at a fixed size so phone and camera photos compare fairly.
PHOTO_MIN_SIDE = 400
PHOTO_MIN_SHARPNESS = 35.0
ID_MIN_SIDE = 400
ID_MIN_SHARPNESS = 70.0


def check_profile_photo(data: bytes) -> None:
    """One clear, well-lit face, big enough to see. Raises ImageProblem with what to fix."""
    if not _ready():
        return
    img, short_side = _decode(data)
    if short_side < PHOTO_MIN_SIDE:
        raise ImageProblem("This photo is too small. Please upload a bigger, clearer photo.")
    faces = _faces(img, 0.8)
    if not faces:
        raise ImageProblem("We couldn't find a face in this photo. Please upload a clear photo of the person's face.")
    main = faces[0]
    if len(faces) > 1 and faces[1].w >= main.w * 0.6:
        raise ImageProblem("This photo has more than one person. Please upload a photo of only the bride or groom.")
    if main.h < img.shape[0] * 0.08:
        raise ImageProblem("The face is too small in this photo. Please upload a closer photo.")
    face = _gray(img, main, width=256)
    brightness = float(face.mean())
    if brightness < 45:
        raise ImageProblem("This photo is too dark. Please upload a photo taken in good light.")
    if brightness > 230:
        raise ImageProblem("This photo is too bright. Please upload a clearer photo.")
    sharpness = _sharpness(face)
    if sharpness < PHOTO_MIN_SHARPNESS:
        raise ImageProblem("This photo is blurry. Please upload a sharp, clear photo.")
    log.info("PHOTOS", f"Photo accepted: face {main.w:.0f}px, sharpness {sharpness:.0f}, brightness {brightness:.0f}")


def check_id_card(data: bytes, front: bool, card: str = "ID card") -> None:
    """Readable card photo; the front must show the holder's photo. PDFs are not checked here.
    Every message starts with what to upload, e.g. "Upload a clear photo of the front of your PAN card"."""
    if not _ready():
        return
    side = "front" if front else "back"
    try:
        img, short_side = _decode(data)
    except ImageProblem:
        message = f"Upload a JPEG or PNG photo of the {side} of your {card}. This file can't be opened."
        raise ImageProblem(message) from None
    if short_side < ID_MIN_SIDE:
        raise ImageProblem(f"Upload a bigger photo of the {side} of your {card}. This one is too small to read.")
    gray = _gray(img, width=1000)
    brightness = float(gray.mean())
    if brightness < 40:
        raise ImageProblem(f"Upload a photo of your {card} taken in good light. This one is too dark to read.")
    sharpness = _sharpness(gray)
    if sharpness < ID_MIN_SHARPNESS:
        raise ImageProblem(f"Upload a sharp photo of your {card} where all the text can be read. This one is blurry.")
    if front and not _faces(img, 0.6):
        raise ImageProblem(
            f"Upload the correct ID proof: a clear photo of the front of your {card}, showing your photo on the card."
        )
    log.info("PARTNERS", f"ID {'front' if front else 'back'} accepted: sharpness {sharpness:.0f}")
