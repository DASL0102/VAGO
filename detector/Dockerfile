# =============================================================================
# VAGO Detector (Python 3.11 + OpenCV + MediaPipe Hands)
# =============================================================================
FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib

RUN apt-get update && apt-get install -y --no-install-recommends \
    libegl1 \
    libegl-mesa0 \
    libgl1 \
    libgl1-mesa-dri \
    libgles2 \
    libglib2.0-0 \
    libglx-mesa0 \
    libgtk-3-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    libxcb-xinerama0 \
    v4l-utils \
    && rm -rf /var/lib/apt/lists/* \
    && ldconfig \
    && ldconfig -p | grep -q "libEGL.so.1"

WORKDIR /app

COPY detector/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && python3 -c "from mediapipe.tasks.python.core import mediapipe_c_bindings; mediapipe_c_bindings.load_raw_library(); print('MediaPipe native lib OK')"

COPY detector/vision_detector.py ./vision_detector.py
COPY detector/test_detector.py ./test_detector.py
COPY detector/hand_landmarker.task ./hand_landmarker.task
COPY detector/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN chmod +x /usr/local/bin/docker-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
