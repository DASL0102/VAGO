# =============================================================================
# VAGO Lexer (C++17 + DeSiGNAR) — Multi-stage Dockerfile
# =============================================================================
FROM ubuntu:24.04 AS tools

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    cmake \
    git \
    ninja-build \
    && rm -rf /var/lib/apt/lists/*

FROM tools AS designar
ARG DESIGNAR_REPO=https://github.com/R3mmurd/DeSiGNAR.git
# DeSiGNAR v4.0.1
ARG DESIGNAR_REF=f429bbd2250cc5d53547ad39d622d9f1dec4e989
RUN git init -q /tmp/DeSiGNAR \
    && git -C /tmp/DeSiGNAR fetch --depth 1 "${DESIGNAR_REPO}" "${DESIGNAR_REF}" \
    && git -C /tmp/DeSiGNAR checkout --detach FETCH_HEAD \
    && cmake -S /tmp/DeSiGNAR -B /tmp/DeSiGNAR/build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DDESIGNAR_BUILD_TESTS=OFF \
        -DDESIGNAR_BUILD_SAMPLES=OFF \
    && cmake --build /tmp/DeSiGNAR/build --parallel 4 \
    && cmake --install /tmp/DeSiGNAR/build \
    && rm -rf /tmp/DeSiGNAR

# El entorno de desarrollo usa el mismo compilador y la misma biblioteca que el lexer.
# Las fuentes se montan al abrir el proyecto en VS Code.
FROM tools AS development
RUN apt-get update && apt-get install -y --no-install-recommends \
    gdb openssh-client pkg-config \
    qt6-base-dev qt6-declarative-dev qt6-declarative-dev-tools qt6-multimedia-dev \
    qml6-module-qtqml qml6-module-qtqml-models qml6-module-qtqml-workerscript \
    qml6-module-qtquick qml6-module-qtquick-controls qml6-module-qtquick-layouts \
    qml6-module-qtquick-shapes qml6-module-qtquick-templates qml6-module-qtquick-window \
    qml6-module-qtmultimedia qt6-qpa-plugins fonts-dejavu-core \
    libgl1-mesa-dri libegl-mesa0 libgtk-3-0t64 libxcb-xinerama0 v4l-utils \
    libbz2-1.0 libexpat1 libffi8 libgdbm6t64 libgdbm-compat4t64 liblzma5 \
    libncursesw6 libreadline8t64 libsqlite3-0 libuuid1 libportaudio2 \
    && rm -rf /var/lib/apt/lists/*

# Mantener Python 3.11 del detector sin cambiar el Python del sistema.
COPY --from=python:3.11-slim-bookworm /usr/local/ /usr/local/
ENV VIRTUAL_ENV=/opt/vago-venv
ENV PATH="${VIRTUAL_ENV}/bin:/usr/lib/qt6/bin:${PATH}" PYTHONUNBUFFERED=1
COPY detector/requirements.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    ldconfig && python3.11 -m venv "${VIRTUAL_ENV}" \
    && python -m pip install --timeout 120 --retries 5 -r /tmp/requirements.txt \
    && python -m pip check
# Bibliotecas para el teclado de Qt y el motor gráfico nativo de MediaPipe.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libxkbcommon-dev libgles2 \
    && rm -rf /var/lib/apt/lists/* \
    && python -c "from mediapipe.tasks.python.core import mediapipe_c_bindings; mediapipe_c_bindings.load_raw_library()"
COPY --from=designar /usr/local/ /usr/local/
# Docker Desktop puede montar la carpeta de Windows con UID 0.
RUN ldconfig \
    && install -d -o ubuntu -g ubuntu /workspaces/VAGO \
    && git config --system --add safe.directory /workspaces/VAGO
USER ubuntu
WORKDIR /workspaces/VAGO
CMD ["sleep", "infinity"]

FROM designar AS builder
# Compilar VAGO Lexer y sus 33 pruebas CTest
WORKDIR /src
COPY CMakeLists.txt CMakePresets.json ./
COPY compiler ./compiler
RUN cmake --preset docker \
    && cmake --build --preset docker-release \
    && ctest --preset docker-release

# =============================================================================
# Etapa de ejecución ligera
# =============================================================================
FROM ubuntu:24.04 AS runtime

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /usr/local/lib /usr/local/lib
COPY --from=builder /src/build/docker/Release/vago_lexer /usr/local/bin/vago_lexer
COPY --from=builder /src/build/docker/Release/vago_lexer_tests /usr/local/bin/vago_lexer_tests
COPY examples /app/examples
COPY docker/compiler/entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN ldconfig && chmod +x /usr/local/bin/docker-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["--watch", "/shared/session.vago"]
