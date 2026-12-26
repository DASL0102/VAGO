#!/usr/bin/env bash
set -euo pipefail

run_all_tests() {
    local cases=(
        line polygon operators keywords char
        eof_explicit eof_final_rest eof_natural
        string_simple string_pauses comment
        error_unknown error_raw_text error_raw_string error_quote
        error_comment_unterminated error_comment_nested error_comment_closer
        example2_full example3_full example4_full
        empty_input spaces_only repeated_lexemes after_eof
        unknown_quad_7 leading_zero_number zero_number num_conversion
        utf8_bom_stripped utf8_bom_rejected_raw unified_lexical_error
        reused_instance
    )
    local passed=0
    for c in "${cases[@]}"; do
        vago_lexer_tests "${c}"
        passed=$((passed + 1))
    done
    echo "[vago-lexer] ${passed}/${#cases[@]} pruebas C++ pasaron correctamente."
}

watch_stream() {
    local stream_file="$1"
    mkdir -p "$(dirname "${stream_file}")"
    touch "${stream_file}"

    if [ "${RUN_TESTS_ON_START:-1}" = "1" ]; then
        run_all_tests
    fi

    echo "[vago-lexer] Esperando instrucciones en tiempo real desde ${stream_file}..."
    local tmp_line="/tmp/vago_live_line.vago"

    # Leer nuevas líneas emitidas por el detector y tokenizar cada instrucción al instante
    tail -n 0 -F "${stream_file}" 2>/dev/null | while IFS= read -r line; do
        # Ignorar líneas vacías
        if [ -z "${line// }" ]; then
            continue
        fi
        printf '%s\n' "${line}" > "${tmp_line}"
        echo "------------------------------------------------------------"
        echo "[vago-lexer] Entrada: ${line}"
        if ! vago_lexer "${tmp_line}"; then
            echo "[vago-lexer] Error léxico en la línea recibida (continuando escucha)..."
        fi
    done
}

case "${1:-}" in
    --test)
        run_all_tests
        ;;
    --watch)
        watch_stream "${2:-/shared/session.vago}"
        ;;
    *)
        exec vago_lexer "$@"
        ;;
esac
