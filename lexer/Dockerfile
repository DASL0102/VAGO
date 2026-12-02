# =============================================================================
# VAGO Lexer (C++17 + DeSiGNAR) — Multi-stage Dockerfile
# =============================================================================
FROM ubuntu:24.04 AS builder

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    cmake \
    git \
    ninja-build \
    && rm -rf /var/lib/apt/lists/*

# Clonar, compilar e instalar DeSiGNAR desde el repositorio oficial
ARG DESIGNAR_REPO=https://github.com/R3mmurd/DeSiGNAR.git
ARG DESIGNAR_REF=main

RUN git clone --depth 1 --branch "${DESIGNAR_REF}" "${DESIGNAR_REPO}" /tmp/DeSiGNAR \
    && cmake -S /tmp/DeSiGNAR -B /tmp/DeSiGNAR/build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DDESIGNAR_BUILD_TESTS=OFF \
        -DDESIGNAR_BUILD_SAMPLES=OFF \
    && cmake --build /tmp/DeSiGNAR/build \
    && cmake --install /tmp/DeSiGNAR/build \
    && rm -rf /tmp/DeSiGNAR

# Compilar VAGO Lexer y sus 33 pruebas CTest
WORKDIR /src/lexer
COPY lexer/CMakeLists.txt ./
COPY lexer/include ./include
COPY lexer/src ./src
COPY lexer/tests ./tests
COPY lexer/examples ./examples

RUN cmake -S . -B build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_PREFIX_PATH=/usr/local \
        -DBUILD_TESTING=ON \
    && cmake --build build \
    && ctest --test-dir build --output-on-failure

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
COPY --from=builder /src/lexer/build/vago_lexer /usr/local/bin/vago_lexer
COPY --from=builder /src/lexer/build/vago_lexer_tests /usr/local/bin/vago_lexer_tests
COPY --from=builder /src/lexer/examples /app/examples
COPY lexer/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN ldconfig && chmod +x /usr/local/bin/docker-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["--watch", "/shared/session.vago"]
