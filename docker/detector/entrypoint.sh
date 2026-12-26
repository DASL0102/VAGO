#!/usr/bin/env bash
set -euo pipefail

if [ "${1:-}" = "--test" ]; then
    exec python3 -m detector.tests.test_detector
fi

STREAM_FILE="${VAGO_STREAM_FILE:-/shared/session.vago}"
METADATA_FILE="${VAGO_METADATA_FILE:-/shared/metadata.jsonl}"

mkdir -p "$(dirname "${STREAM_FILE}")"
mkdir -p "$(dirname "${METADATA_FILE}")"
touch "${STREAM_FILE}"

# Construir argumentos base del detector
ARGS=(--metadata-out "${METADATA_FILE}")

if [ "${VAGO_HEADLESS:-0}" = "1" ]; then
    ARGS+=(--headless)
fi

if [ "${VAGO_EXIT_ON_EOF:-0}" = "1" ]; then
    ARGS+=(--exit-on-eof)
fi

if [ -n "${VAGO_EOF_TOKEN:-}" ]; then
    ARGS+=(--eof-token "${VAGO_EOF_TOKEN}")
fi

if [ -n "${VAGO_VIDEO:-}" ]; then
    ARGS+=(--video "${VAGO_VIDEO}")
fi

echo "[vago-detector] Iniciando detección. Tokens -> ${STREAM_FILE} | Metadatos -> ${METADATA_FILE}" >&2

# stdbuf -oL garantiza vaciado línea a línea para que el contenedor lexer procese cada instrucción al instante
python3 /app/detector/src/vision_detector.py "${ARGS[@]}" "$@" | stdbuf -oL tee -a "${STREAM_FILE}"
