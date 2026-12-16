import os
import re
from pathlib import Path

COLLECTOR_MEDIA_ROOT = os.getenv("COLLECTOR_MEDIA_ROOT", "/media/seagatefatgreenNADD046Gunified/unifiedcollector")
_MEDIA_CONFINEMENT_ROOT = (Path(COLLECTOR_MEDIA_ROOT) / "media").resolve()

MEDIA_DERIVED_PATH = Path(os.getenv("MEDIA_DERIVED_PATH", "/media/seagatefatgreenNADD046Gunified/unifiedanalyzer/media_derived")).resolve()
PDF_IMAGE_DIR = MEDIA_DERIVED_PATH / "pdf_images"
VIDEO_FRAME_DIR = MEDIA_DERIVED_PATH / "video_frames"
MODEL_DIR = MEDIA_DERIVED_PATH / "models"

_DERIVED_MARKER = "media_derived/"
_COLLECTOR_MEDIA_SEGMENT_RE = re.compile(r"(?:^|/)media/")


def resolve_media_path(file_path: str | None) -> Path | None:
    if not file_path:
        return None
    raw = str(file_path).replace("\\", "/")
    try:
        idx = raw.find(_DERIVED_MARKER)
        if idx != -1:
            tail = raw[idx + len(_DERIVED_MARKER):].lstrip("/")
            full = (MEDIA_DERIVED_PATH / tail).resolve()
            full.relative_to(MEDIA_DERIVED_PATH)
        else:
            match = _COLLECTOR_MEDIA_SEGMENT_RE.search(raw)
            if not match:
                return None
            rel = raw[match.end() - len("media/"):].lstrip("/")
            full = (Path(COLLECTOR_MEDIA_ROOT) / rel).resolve()
            full.relative_to(_MEDIA_CONFINEMENT_ROOT)
    except (ValueError, OSError):
        return None
    if not full.is_file():
        return None
    return full
