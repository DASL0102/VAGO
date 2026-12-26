#!/usr/bin/env bash
# Comprobación local del entorno de desarrollo, sin cámara ni servidor gráfico.
set -euo pipefail
cd "$(dirname "$0")/../.."

gdb --version | sed -n '1p'
cmake --preset docker
cmake --build --preset docker-debug
ctest --preset docker-debug
./build/docker/Debug/vago_lexer examples/line.vago

cmake -S docker/development/qt-check -B build/qt-check -G Ninja
cmake --build build/qt-check
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software ./build/qt-check/qt-check

python -m pip check
python - <<'PY'
import sys
from pathlib import Path
import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions, vision
from detector.src.vision_detector import MODEL_FILENAME

assert sys.version_info[:2] == (3, 11), sys.version
print("Python", sys.version, "OpenCV", cv2.__version__, "MediaPipe", mp.__version__)
model = Path("detector/models") / MODEL_FILENAME
options = vision.HandLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model)))
with vision.HandLandmarker.create_from_options(options) as detector:
    frame = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.zeros((128, 128, 3), dtype=np.uint8))
    result = detector.detect(frame)
    assert not result.hand_landmarks
print("MediaPipe HandLandmarker OK")
PY
python -m detector.tests.test_detector
