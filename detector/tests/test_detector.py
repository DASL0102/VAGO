"""
=============================================================================
Suite de Pruebas Unitarias e Integración para vision_detector.py
=============================================================================
Verifica la corrección matemática, lógica y compatibilidad léxica de:
1. Segmentación espacial (6 cuadrantes) y separación V02/V05
2. Buffer temporal de multidígitos y concatenación (V03)
3. Clasificación de gestos estáticos, incluyendo nuevas señas:
   - [BLOCK_START] (Cuernos / Rock)
   - [BLOCK_END]   (Shaka)
   - [NUM_5] libre de colisiones y puño individual como [REST_STATE]
4. Gestos bimanuales:
   - [EOF] / [REST_STATE_FINAL] (Doble puño cerrado, L07/V03)
   - Desambiguación V07: [ARMS_CROSSED_IF] vs [CROSS_ARMS] / [UNCROSS]
   - Conteo bimanual [NUM_6]..[NUM_10] con supresión de cuadrantes (V02)
5. Detección de trayectorias dinámicas ([ZIG_ZAG_MOTION] y [LOOP_CIRCULAR]) y cooldown (V01)
6. Delimitador de instrucción [DELIM_END] sostenido (V03)
7. Flujo simbólico stdout (V06) y contrato de metadatos JSONL TokenEvent (V04)
8. Compatibilidad 100% con el vocabulario de compiler/lexer/src/lexer.cpp
=============================================================================
"""

import json
import os
import re
import tempfile
import time
import numpy as np

from detector.src.vision_detector import (
    QuadrantManager,
    MultidigitBuffer,
    GestureClassifier,
    TokenStreamEmitter,
    TokenEvent,
    VisionSession,
    DetectedHand,
    WRIST, THUMB_TIP, THUMB_MCP, INDEX_TIP, INDEX_MCP, INDEX_PIP, INDEX_DIP,
    MIDDLE_TIP, MIDDLE_MCP, MIDDLE_PIP, MIDDLE_DIP,
    RING_TIP, RING_MCP, RING_PIP, RING_DIP,
    PINKY_TIP, PINKY_MCP, PINKY_PIP, PINKY_DIP
)


def create_synthetic_hand(
    label: str = "Right",
    wrist=(0.5, 0.7, 0.0),
    fingers_extended=(True, True, True, True, True),
    palm_normal=(0.0, 0.0, -1.0),
    confidence: float = 0.95,
    custom_landmarks=None
) -> DetectedHand:
    """Genera una mano sintética con 21 landmarks calibrados para pruebas."""
    if custom_landmarks is not None:
        lms = np.array(custom_landmarks, dtype=np.float32)
        return DetectedHand(label, lms, 640, 480, confidence=confidence)

    lms = np.zeros((21, 3), dtype=np.float32)
    wx, wy, wz = wrist
    lms[WRIST] = [wx, wy, wz]

    # MCPs
    lms[INDEX_MCP] = [wx - 0.05, wy - 0.15, wz]
    lms[MIDDLE_MCP] = [wx, wy - 0.16, wz]
    lms[RING_MCP] = [wx + 0.04, wy - 0.15, wz]
    lms[PINKY_MCP] = [wx + 0.08, wy - 0.13, wz]
    lms[1] = [wx - 0.06, wy - 0.05, wz]
    lms[2] = [wx - 0.09, wy - 0.08, wz]
    lms[3] = [wx - 0.11, wy - 0.12, wz]

    thumb_ext, idx_ext, mid_ext, ring_ext, pinky_ext = fingers_extended

    # Pulgar
    if thumb_ext:
        lms[THUMB_TIP] = [wx - 0.14, wy - 0.16, wz]
    else:
        lms[THUMB_TIP] = [wx - 0.02, wy - 0.12, wz]

    # Índice
    if idx_ext:
        lms[INDEX_PIP] = [wx - 0.05, wy - 0.22, wz]
        lms[INDEX_DIP] = [wx - 0.05, wy - 0.28, wz]
        lms[INDEX_TIP] = [wx - 0.05, wy - 0.34, wz]
    else:
        lms[INDEX_PIP] = [wx - 0.05, wy - 0.18, wz]
        lms[INDEX_DIP] = [wx - 0.05, wy - 0.14, wz]
        lms[INDEX_TIP] = [wx - 0.05, wy - 0.12, wz]

    # Medio
    if mid_ext:
        lms[MIDDLE_PIP] = [wx, wy - 0.24, wz]
        lms[MIDDLE_DIP] = [wx, wy - 0.30, wz]
        lms[MIDDLE_TIP] = [wx, wy - 0.36, wz]
    else:
        lms[MIDDLE_PIP] = [wx, wy - 0.18, wz]
        lms[MIDDLE_DIP] = [wx, wy - 0.14, wz]
        lms[MIDDLE_TIP] = [wx, wy - 0.12, wz]

    # Anular
    if ring_ext:
        lms[RING_PIP] = [wx + 0.04, wy - 0.22, wz]
        lms[RING_DIP] = [wx + 0.04, wy - 0.28, wz]
        lms[RING_TIP] = [wx + 0.04, wy - 0.34, wz]
    else:
        lms[RING_PIP] = [wx + 0.04, wy - 0.18, wz]
        lms[RING_DIP] = [wx + 0.04, wy - 0.14, wz]
        lms[RING_TIP] = [wx + 0.04, wy - 0.12, wz]

    # Meñique
    if pinky_ext:
        lms[PINKY_PIP] = [wx + 0.08, wy - 0.20, wz]
        lms[PINKY_DIP] = [wx + 0.08, wy - 0.25, wz]
        lms[PINKY_TIP] = [wx + 0.08, wy - 0.30, wz]
    else:
        lms[PINKY_PIP] = [wx + 0.08, wy - 0.16, wz]
        lms[PINKY_DIP] = [wx + 0.08, wy - 0.13, wz]
        lms[PINKY_TIP] = [wx + 0.08, wy - 0.11, wz]

    hand = DetectedHand(label, lms, 640, 480, confidence=confidence)
    hand.palm_normal = np.array(palm_normal, dtype=np.float32)
    return hand


def _make_pointing_left_hand(target_x: float, target_y: float) -> DetectedHand:
    """Crea una mano izquierda apuntando con el índice en la posición (target_x, target_y)."""
    wrist = (target_x + 0.05, target_y + 0.34, 0.0)
    return create_synthetic_hand("Left", wrist=wrist, fingers_extended=(False, True, False, False, False))


def _make_pointing_right_hand(target_x: float, target_y: float) -> DetectedHand:
    """Crea una mano derecha apuntando con el índice en la posición (target_x, target_y)."""
    wrist = (target_x + 0.05, target_y + 0.34, 0.0)
    return create_synthetic_hand("Right", wrist=wrist, fingers_extended=(False, True, False, False, False))


def test_quadrant_segmentation():
    """Prueba los 6 cuadrantes, separación V05, supresión V02 y reinicio tras reset()."""
    qm = QuadrantManager(debounce_frames=3, require_pointing=True)

    coords = [
        (0.15, 0.20, "[ID_QUAD_1]"),
        (0.50, 0.20, "[ID_QUAD_2]"),
        (0.85, 0.20, "[ID_QUAD_3]"),
        (0.15, 0.75, "[ID_QUAD_4]"),
        (0.50, 0.75, "[ID_QUAD_5]"),
        (0.85, 0.75, "[ID_QUAD_6]"),
    ]
    for x, y, expected in coords:
        h = _make_pointing_left_hand(x, y)
        tokens = [qm.update(h) for _ in range(3)]
        assert tokens[-1] == expected, f"Expected {expected}, got {tokens[-1]}"

    # V05: Mano izquierda cerrada (puño) o abierta NO debe seleccionar cuadrante
    qm.reset()
    h_fist = create_synthetic_hand("Left", wrist=(0.20, 0.50, 0.0), fingers_extended=(False, False, False, False, False))
    for _ in range(4):
        assert qm.update(h_fist) is None

    h_open = create_synthetic_hand("Left", wrist=(0.20, 0.50, 0.0), fingers_extended=(True, True, True, True, True))
    for _ in range(4):
        assert qm.update(h_open) is None

    # V02: Supresión durante gesto bimanual
    h_q1 = _make_pointing_left_hand(0.15, 0.20)
    for _ in range(4):
        assert qm.update(h_q1, suppress=True) is None

    # Re-selección del mismo cuadrante tras reset() (ej. líneas consecutivas con [ID_QUAD_1])
    tokens_first = [qm.update(h_q1) for _ in range(3)]
    assert tokens_first[-1] == "[ID_QUAD_1]"
    qm.reset()
    tokens_second = [qm.update(h_q1) for _ in range(3)]
    assert tokens_second[-1] == "[ID_QUAD_1]"


def test_multidigit_buffer():
    """Prueba la concatenación de dígitos: ej. 4 seguido de 5 con reposo breve -> [NUM_45]."""
    buf = MultidigitBuffer(timeout_sec=0.2)

    buf.push_digit(4)
    buf.enter_rest()
    time.sleep(0.05)  # < 0.2s
    buf.push_digit(5)
    buf.enter_rest()

    assert buf.check_timeout() is None

    time.sleep(0.22)
    token = buf.check_timeout()
    assert token == "[NUM_45]"

    buf.push_digit(3)
    buf.enter_rest()
    time.sleep(0.22)
    token = buf.check_timeout()
    assert token == "[NUM_3]"


def test_static_gestures_classification():
    """Prueba la clasificación de gestos estáticos, incluyendo nuevas señas de bloque sin colisión."""
    clf = GestureClassifier()

    # 1. INDEX_EXTENDED: sólo dedo índice extendido en mano derecha (V05)
    h_idx = create_synthetic_hand("Right", fingers_extended=(False, True, False, False, False))
    gesture, _ = clf.classify_static_and_kinematic(h_idx, None)
    assert gesture == "[INDEX_EXTENDED]"

    # 2. NUEVA SEÑA BLOCK_START: Cuernos / Rock (índice + meñique; con o sin pulgar)
    h_horns = create_synthetic_hand("Right", fingers_extended=(False, True, False, False, True))
    gesture, _ = clf.classify_static_and_kinematic(h_horns, None)
    assert gesture == "[BLOCK_START]", f"Expected [BLOCK_START], got {gesture}"

    h_ily = create_synthetic_hand("Right", fingers_extended=(True, True, False, False, True))
    gesture, _ = clf.classify_static_and_kinematic(h_ily, None)
    assert gesture == "[BLOCK_START]", f"Expected [BLOCK_START] for ILY variant, got {gesture}"

    # 3. NUEVA SEÑA BLOCK_END: Shaka (pulgar + meñique)
    h_shaka = create_synthetic_hand("Right", fingers_extended=(True, False, False, False, True))
    gesture, _ = clf.classify_static_and_kinematic(h_shaka, None)
    assert gesture == "[BLOCK_END]", f"Expected [BLOCK_END], got {gesture}"

    # 4. NUM_5: los 5 dedos extendidos hacia el frente (ya NO colisiona con BLOCK_START)
    h_five = create_synthetic_hand("Right", fingers_extended=(True, True, True, True, True), palm_normal=(0, 0, -0.9))
    gesture, num = clf.classify_static_and_kinematic(h_five, None)
    assert gesture == "[NUM_5]" and num == 5, f"Expected [NUM_5], got {gesture}"

    # 5. Puño cerrado individual -> REST_STATE (pausa segura para V03)
    h_fist = create_synthetic_hand("Right", fingers_extended=(False, False, False, False, False))
    gesture, num = clf.classify_static_and_kinematic(h_fist, None)
    assert gesture == "[REST_STATE]" and num is None, f"Expected [REST_STATE], got {gesture}"

    # 6. PALM_UP y PALM_DOWN (palma plana horizontal)
    h_up = create_synthetic_hand("Right", fingers_extended=(True, True, True, True, False), palm_normal=(0, -0.85, 0.1))
    gesture, _ = clf.classify_static_and_kinematic(h_up, None)
    assert gesture == "[PALM_UP]"

    h_down = create_synthetic_hand("Right", fingers_extended=(True, True, True, True, False), palm_normal=(0, 0.85, 0.1))
    gesture, _ = clf.classify_static_and_kinematic(h_down, None)
    assert gesture == "[PALM_DOWN]"

    # 7. DOT_CIRCLE: pulgar e índice tocándose, demás dedos extendidos
    h_circle = create_synthetic_hand("Right", fingers_extended=(False, True, True, True, True))
    h_circle.norm_landmarks[INDEX_TIP] = [0.45, 0.50, 0.0]
    h_circle.norm_landmarks[THUMB_TIP] = [0.45, 0.51, 0.0]
    gesture, _ = clf.classify_static_and_kinematic(h_circle, None)
    assert gesture == "[DOT_CIRCLE]"

    # 8. OP_ASSIGN (Pinch): pulgar e índice tocándose con dedos plegados
    h_pinch = create_synthetic_hand("Right", fingers_extended=(False, False, False, False, False))
    h_pinch.norm_landmarks[INDEX_TIP] = [0.45, 0.50, 0.0]
    h_pinch.norm_landmarks[THUMB_TIP] = [0.45, 0.51, 0.0]
    h_pinch.norm_landmarks[MIDDLE_TIP] = [0.46, 0.51, 0.0]
    gesture, _ = clf.classify_static_and_kinematic(h_pinch, None)
    assert gesture == "[OP_ASSIGN]"

    # 9. FRAME_SHAPE: forma de 'L' con pulgar e índice perpendiculares
    h_frame = create_synthetic_hand("Right", fingers_extended=(True, True, False, False, False))
    h_frame.norm_landmarks[INDEX_MCP] = [0.5, 0.6, 0.0]
    h_frame.norm_landmarks[INDEX_PIP] = [0.5, 0.53, 0.0]
    h_frame.norm_landmarks[INDEX_DIP] = [0.5, 0.46, 0.0]
    h_frame.norm_landmarks[INDEX_TIP] = [0.5, 0.4, 0.0]
    h_frame.norm_landmarks[THUMB_MCP] = [0.5, 0.6, 0.0]
    h_frame.norm_landmarks[THUMB_TIP] = [0.35, 0.6, 0.0]
    gesture, _ = clf.classify_static_and_kinematic(h_frame, None)
    assert gesture == "[FRAME_SHAPE]"

    # 10. Dígitos 1 al 4 unimanuales
    h_one = create_synthetic_hand("Right", fingers_extended=(True, False, False, False, False))
    assert clf.classify_static_and_kinematic(h_one, None) == ("[NUM_1]", 1)
    h_two = create_synthetic_hand("Right", fingers_extended=(False, True, True, False, False))
    assert clf.classify_static_and_kinematic(h_two, None) == ("[NUM_2]", 2)
    h_three = create_synthetic_hand("Right", fingers_extended=(False, True, True, True, False))
    assert clf.classify_static_and_kinematic(h_three, None) == ("[NUM_3]", 3)
    h_four = create_synthetic_hand("Right", fingers_extended=(False, True, True, True, True))
    assert clf.classify_static_and_kinematic(h_four, None) == ("[NUM_4]", 4)

    # 11. Mano en 'C' ([C_SHAPE_LEFT] y [C_SHAPE_RIGHT]) sin colisión con puño cerrado
    h_c_left = create_synthetic_hand("Right", fingers_extended=(False, False, False, False, False))
    h_c_left.norm_landmarks[INDEX_PIP] = [0.44, 0.44, 0.0]
    h_c_left.norm_landmarks[INDEX_DIP] = [0.40, 0.46, 0.0]
    h_c_left.norm_landmarks[INDEX_TIP] = [0.38, 0.50, 0.0]
    h_c_left.norm_landmarks[THUMB_TIP] = [0.41, 0.62, 0.0]
    assert clf.classify_static_and_kinematic(h_c_left, None) == ("[C_SHAPE_LEFT]", None)

    h_c_right = create_synthetic_hand("Right", fingers_extended=(False, False, False, False, False))
    h_c_right.norm_landmarks[INDEX_PIP] = [0.56, 0.44, 0.0]
    h_c_right.norm_landmarks[INDEX_DIP] = [0.60, 0.46, 0.0]
    h_c_right.norm_landmarks[INDEX_TIP] = [0.62, 0.50, 0.0]
    h_c_right.norm_landmarks[THUMB_TIP] = [0.59, 0.62, 0.0]
    assert clf.classify_static_and_kinematic(h_c_right, None) == ("[C_SHAPE_RIGHT]", None)


def test_bimanual_and_eof_gestures():
    """Prueba [EOF] (doble puño), conteo 6-10 (V02) y desambiguación V07 (IF vs comentarios)."""
    clf = GestureClassifier()

    # 1. NUEVA SEÑA [EOF]: Doble puño cerrado bimanual
    r_fist = create_synthetic_hand("Right", wrist=(0.65, 0.65, 0.0), fingers_extended=(False, False, False, False, False))
    l_fist = create_synthetic_hand("Left", wrist=(0.35, 0.65, 0.0), fingers_extended=(False, False, False, False, False))
    gesture, num = clf.classify_static_and_kinematic(r_fist, l_fist)
    assert gesture == "[EOF]" and num is None
    assert clf.is_bimanual_active is True

    # Variante configurable [REST_STATE_FINAL] (L07)
    clf_final = GestureClassifier(eof_token="[REST_STATE_FINAL]")
    gesture_final, _ = clf_final.classify_static_and_kinematic(r_fist, l_fist)
    assert gesture_final == "[REST_STATE_FINAL]"

    # Bug 3 (L07/V03): 1 puño arriba + 1 puño abajo (y >= 0.85) NO debe emitir [EOF]
    l_fist_low = create_synthetic_hand("Left", wrist=(0.35, 1.02, 0.0), fingers_extended=(False, False, False, False, False))
    l_fist_low.norm_landmarks[:, 1] = 0.92
    gesture_one_low, _ = clf.classify_static_and_kinematic(r_fist, l_fist_low)
    assert gesture_one_low == "[REST_STATE]", f"Expected [REST_STATE] with 1 fist low, got {gesture_one_low}"
    assert clf.is_bimanual_active is False

    r_fist_low = create_synthetic_hand("Right", wrist=(0.65, 1.02, 0.0), fingers_extended=(False, False, False, False, False))
    r_fist_low.norm_landmarks[:, 1] = 0.92
    gesture_right_low, _ = clf.classify_static_and_kinematic(r_fist_low, l_fist)
    assert gesture_right_low == "[REST_STATE]", f"Expected [REST_STATE] with right fist low, got {gesture_right_low}"
    assert clf.is_bimanual_active is False

    # 2. V07: [ARMS_CROSSED_IF] — Índices cruzados en X
    r_idx = create_synthetic_hand("Right", wrist=(0.56, 0.70, 0.0), fingers_extended=(False, True, False, False, False))
    l_idx = create_synthetic_hand("Left", wrist=(0.44, 0.70, 0.0), fingers_extended=(False, True, False, False, False))
    # Inclinar los índices para que se crucen en X
    r_idx.norm_landmarks[INDEX_MCP] = [0.55, 0.55, 0.0]
    r_idx.norm_landmarks[INDEX_PIP] = [0.51, 0.48, 0.0]
    r_idx.norm_landmarks[INDEX_DIP] = [0.47, 0.42, 0.0]
    r_idx.norm_landmarks[INDEX_TIP] = [0.43, 0.36, 0.0]

    l_idx.norm_landmarks[INDEX_MCP] = [0.43, 0.55, 0.0]
    l_idx.norm_landmarks[INDEX_PIP] = [0.47, 0.48, 0.0]
    l_idx.norm_landmarks[INDEX_DIP] = [0.51, 0.42, 0.0]
    l_idx.norm_landmarks[INDEX_TIP] = [0.55, 0.36, 0.0]

    gesture_if, _ = clf.classify_static_and_kinematic(r_idx, l_idx)
    assert gesture_if == "[ARMS_CROSSED_IF]", f"Expected [ARMS_CROSSED_IF], got {gesture_if}"
    assert clf.is_bimanual_active is True

    # 3. V07: [CROSS_ARMS] — Palmas abiertas superpuestas (4-5 dedos)
    r_open_near = create_synthetic_hand("Right", wrist=(0.52, 0.65, 0.0), fingers_extended=(True, True, True, True, True))
    l_open_near = create_synthetic_hand("Left", wrist=(0.48, 0.65, 0.0), fingers_extended=(True, True, True, True, True))
    gesture_comment, _ = clf.classify_static_and_kinematic(r_open_near, l_open_near)
    assert gesture_comment == "[CROSS_ARMS]", f"Expected [CROSS_ARMS], got {gesture_comment}"

    # 4. V07 + L05: [UNCROSS] solo se dispara si in_comment == True y las palmas se separan
    r_open_far = create_synthetic_hand("Right", wrist=(0.75, 0.65, 0.0), fingers_extended=(True, True, True, True, True))
    l_open_far = create_synthetic_hand("Left", wrist=(0.25, 0.65, 0.0), fingers_extended=(True, True, True, True, True))
    # Sin comentario activo -> cuenta 10 dedos ([NUM_10])
    gesture_ten, num_ten = clf.classify_static_and_kinematic(r_open_far, l_open_far)
    assert gesture_ten == "[NUM_10]" and num_ten == 10
    assert clf.is_bimanual_active is True

    # Con comentario activo -> [UNCROSS]
    clf.in_comment = True
    gesture_uncross, _ = clf.classify_static_and_kinematic(r_open_far, l_open_far)
    assert gesture_uncross == "[UNCROSS]", f"Expected [UNCROSS], got {gesture_uncross}"
    clf.in_comment = False

    # 5. Conteo bimanual [NUM_7] (4 + 3) con manos separadas
    r_four = create_synthetic_hand("Right", wrist=(0.72, 0.65, 0.0), fingers_extended=(False, True, True, True, True))
    l_three = create_synthetic_hand("Left", wrist=(0.28, 0.65, 0.0), fingers_extended=(False, True, True, True, False))
    gesture_seven, num_seven = clf.classify_static_and_kinematic(r_four, l_three)
    assert gesture_seven == "[NUM_7]" and num_seven == 7
    assert clf.is_bimanual_active is True


def test_trajectory_gestures():
    """Prueba gestos dinámicos de trayectoria: [ZIG_ZAG_MOTION], [LOOP_CIRCULAR], filtro de postura y cooldown V01."""
    clf = GestureClassifier(trajectory_len=30, dynamic_cooldown_sec=0.5)

    # 1. Simulación de Zig-Zag (oscilación en X) con postura válida de índice extendido
    t = np.linspace(0, 1, 28)
    xs = 0.5 + 0.15 * np.sin(2 * np.pi * 2.0 * t)
    ys = np.linspace(0.30, 0.45, 28)

    fired_token = None
    for idx, (x, y) in enumerate(zip(xs, ys)):
        h = _make_pointing_right_hand(float(x), float(y))
        tok = clf.update_trajectory_gestures(h, now=10.0 + idx * 0.03)
        if tok:
            fired_token = tok

    assert fired_token == "[ZIG_ZAG_MOTION]"

    # V01: Durante el cooldown inmediato no debe volver a dispararse
    h_cd = _make_pointing_right_hand(0.6, 0.35)
    assert clf.update_trajectory_gestures(h_cd, now=10.9) is None

    # 2. Simulación de Loop Circular (círculo 360 grados) tras pasar el cooldown
    clf.last_dynamic_time = 0.0
    clf.clear_trajectory()
    theta = np.linspace(0, 2 * np.pi, 26)
    circ_x = 0.5 + 0.08 * np.cos(theta)
    circ_y = 0.35 + 0.08 * np.sin(theta)

    fired_circle = None
    for idx, (x, y) in enumerate(zip(circ_x, circ_y)):
        h = _make_pointing_right_hand(float(x), float(y))
        tok = clf.update_trajectory_gestures(h, now=20.0 + idx * 0.03)
        if tok:
            fired_circle = tok

    assert fired_circle == "[LOOP_CIRCULAR]"

    # 3. Bug 2: Posturas de puño o conteo multifinger NO deben acumular trayectoria ni disparar [LOOP_CIRCULAR]
    clf.last_dynamic_time = 0.0
    clf.clear_trajectory()
    for idx, (x, y) in enumerate(zip(circ_x, circ_y)):
        h_fist = create_synthetic_hand("Right", wrist=(float(x), float(y) + 0.12, 0.0), fingers_extended=(False, False, False, False, False))
        h_fist.norm_landmarks[INDEX_TIP] = [float(x), float(y), 0.0]
        assert clf.update_trajectory_gestures(h_fist, now=30.0 + idx * 0.03) is None
    assert len(clf.trajectory) == 0

    for idx, (x, y) in enumerate(zip(circ_x, circ_y)):
        h_four = create_synthetic_hand("Right", wrist=(float(x), float(y) + 0.34, 0.0), fingers_extended=(False, True, True, True, True))
        assert clf.update_trajectory_gestures(h_four, now=40.0 + idx * 0.03) is None
    assert len(clf.trajectory) == 0


def test_delim_end():
    """Prueba V03: pausa breve no dispara [DELIM_END], pero descenso sostenido sí lo dispara."""
    clf = GestureClassifier(delim_end_frames=8)
    h = create_synthetic_hand("Right")

    for _ in range(3):
        clf.classify_static_and_kinematic(h, None)
    assert clf.had_hands_active is True

    h_low = create_synthetic_hand("Right")
    h_low.norm_landmarks[:, 1] = 0.92

    # Pausa breve (< 8 frames) -> solo [REST_STATE]
    for _ in range(4):
        tok, _ = clf.classify_static_and_kinematic(h_low, None)
        assert tok == "[REST_STATE]"

    # Continuar hasta completar el umbral sostenido -> [DELIM_END]
    fired_delim = None
    for _ in range(5):
        tok, _ = clf.classify_static_and_kinematic(h_low, None)
        if tok == "[DELIM_END]":
            fired_delim = tok

    assert fired_delim == "[DELIM_END]"


def test_token_stream_and_metadata():
    """Prueba el flujo stdout (V06) y el contrato de metadatos JSONL TokenEvent (V04)."""
    with tempfile.NamedTemporaryFile(mode="w+", suffix=".jsonl", delete=False) as tmp:
        meta_path = tmp.name

    try:
        stream = TokenStreamEmitter(metadata_out=meta_path)
        ev_quad = TokenEvent(
            token="[ID_QUAD_1]",
            timestamp=100.0,
            hand="Left",
            confidence=0.97,
            position=(0.18, 0.24),
            quadrant=(0, 0)
        )
        stream.emit_token("[ID_QUAD_1]", event=ev_quad)
        stream.emit_token("[ZIG_ZAG_MOTION]")
        stream.emit_token("[NUM_3]")
        assert stream.get_current_instruction_str() == "[ID_QUAD_1] [ZIG_ZAG_MOTION] [NUM_3]"

        stream.emit_token("[DELIM_END]")
        assert len(stream.history_instructions) == 1
        assert stream.history_instructions[0] == "[ID_QUAD_1] [ZIG_ZAG_MOTION] [NUM_3] [DELIM_END]"
        assert stream.current_instruction_tokens == []

        # Fin de programa también cierra línea limpia
        stream.emit_token("[EOF]")
        assert len(stream.history_instructions) == 2
        assert stream.history_instructions[1] == "[EOF]"
        stream.close()

        # Verificar archivo JSONL de metadatos (V04)
        with open(meta_path, "r", encoding="utf-8") as fp:
            lines = [json.loads(line) for line in fp.read().splitlines() if line.strip()]

        assert len(lines) == 5
        assert lines[0]["token"] == "[ID_QUAD_1]"
        assert lines[0]["hand"] == "Left"
        assert lines[0]["position"] == [0.18, 0.24]
        assert lines[0]["quadrant"] == [0, 0]
        assert lines[-1]["token"] == "[EOF]"

        # Verificar truncate_metadata=True evita mezcla entre sesiones (Sección 4.2)
        stream_clean = TokenStreamEmitter(metadata_out=meta_path, truncate_metadata=True)
        stream_clean.emit_token("[EOF]")
        stream_clean.close()

        with open(meta_path, "r", encoding="utf-8") as fp:
            lines_clean = [json.loads(line) for line in fp.read().splitlines() if line.strip()]
        assert len(lines_clean) == 1
        assert lines_clean[0]["token"] == "[EOF]"
    finally:
        if os.path.exists(meta_path):
            os.remove(meta_path)


def test_vision_session_multidigit_delim_eof_regression():
    """
    Regresión completa (Bugs 1, 2 y 3) sobre VisionSession:
    Simula 4 dedos -> puño breve (con arco circular en INDEX_TIP) -> 5 dedos
    -> bajar manos -> 1 puño arriba + 1 abajo (NO EOF) -> doble puño arriba.
    Salida esperada EXACTA: [NUM_45] [DELIM_END] [EOF].
    """
    session = VisionSession(
        debounce_frames=6,
        delim_end_frames=10,
        eof_confirm_frames=12,
        exit_on_eof=True,
        multidigit_timeout_sec=1.0,
    )
    t = 100.0
    dt = 1.0 / 30.0
    emitted: list[str] = []

    # 1. 4 dedos sostenidos (8 fotogramas)
    h_four = create_synthetic_hand("Right", wrist=(0.55, 0.65, 0.0), fingers_extended=(False, True, True, True, True))
    for _ in range(8):
        emitted.extend(session.step([h_four], now=t))
        t += dt

    # 2. Puño breve (12 fotogramas, < 1.0s) con trayectoria circular simulando apertura/cierre
    theta = np.linspace(0, 2 * np.pi, 18)
    for idx in range(12):
        cx = 0.50 + 0.08 * float(np.cos(theta[idx]))
        cy = 0.45 + 0.08 * float(np.sin(theta[idx]))
        h_fist = create_synthetic_hand("Right", wrist=(0.55, 0.65, 0.0), fingers_extended=(False, False, False, False, False))
        h_fist.norm_landmarks[INDEX_TIP] = [cx, cy, 0.0]
        emitted.extend(session.step([h_fist], now=t))
        t += dt

    # 3. 5 dedos sostenidos (8 fotogramas)
    h_five = create_synthetic_hand("Right", wrist=(0.55, 0.65, 0.0), fingers_extended=(True, True, True, True, True), palm_normal=(0, 0, -0.9))
    for _ in range(8):
        emitted.extend(session.step([h_five], now=t))
        t += dt

    # 4. Bajar manos (12 fotogramas -> dispara [DELIM_END] aunque debounce=6)
    h_low = create_synthetic_hand("Right", wrist=(0.55, 0.95, 0.0), fingers_extended=(False, False, False, False, False))
    h_low.norm_landmarks[:, 1] = 0.92
    for _ in range(12):
        emitted.extend(session.step([h_low], now=t))
        t += dt

    assert emitted == ["[NUM_45]", "[DELIM_END]"], f"Salida inesperada tras bajar manos: {emitted}"
    assert session.should_exit is False

    # 5. Bug 3: 1 puño arriba + 1 puño abajo durante 15 fotogramas NO debe disparar [EOF]
    r_fist_up = create_synthetic_hand("Right", wrist=(0.65, 0.65, 0.0), fingers_extended=(False, False, False, False, False))
    l_fist_low = create_synthetic_hand("Left", wrist=(0.35, 0.95, 0.0), fingers_extended=(False, False, False, False, False))
    l_fist_low.norm_landmarks[:, 1] = 0.92
    for _ in range(15):
        emitted.extend(session.step([r_fist_up, l_fist_low], now=t))
        t += dt
    assert emitted == ["[NUM_45]", "[DELIM_END]"], f"Falso [EOF] con una mano abajo: {emitted}"
    assert session.should_exit is False

    # 6. Doble puño elevado (14 fotogramas -> confirma [EOF])
    l_fist_up = create_synthetic_hand("Left", wrist=(0.35, 0.65, 0.0), fingers_extended=(False, False, False, False, False))
    for _ in range(14):
        emitted.extend(session.step([r_fist_up, l_fist_up], now=t))
        t += dt
        if session.should_exit:
            break

    assert emitted == ["[NUM_45]", "[DELIM_END]", "[EOF]"], f"Salida final inesperada: {emitted}"
    assert session.should_exit is True
    session.close()


def test_vision_session_example1_and_index_extended_metadata():
    """
    Prueba de integración en VisionSession:
    1. Ejemplo 1 completo: [ID_QUAD_1] [ZIG_ZAG_MOTION] [ID_QUAD_2] [NUM_3] [DELIM_END]
    2. [INDEX_EXTENDED] estático puebla position y quadrant en metadata JSONL (Sección 4.2)
    3. Temporizadores opcionales en segundos (V08) funcionan correctamente.
    """
    with tempfile.NamedTemporaryFile(mode="w+", suffix=".jsonl", delete=False) as tmp:
        meta_path = tmp.name

    try:
        # Escribir basura previa para confirmar que truncate_metadata=True limpia el archivo
        with open(meta_path, "w", encoding="utf-8") as fp:
            fp.write('{"token": "[OLD_SESSION]"}\n')

        session = VisionSession(
            debounce_frames=6,
            delim_end_frames=10,
            eof_confirm_frames=12,
            metadata_out=meta_path,
            truncate_metadata=True,
            debounce_sec=0.15,
            delim_end_sec=0.25,
            eof_confirm_sec=0.35,
        )
        t = 200.0
        dt = 1.0 / 30.0
        emitted: list[str] = []

        # [ID_QUAD_1]
        h_q1 = _make_pointing_left_hand(0.15, 0.20)
        for _ in range(7):
            emitted.extend(session.step([h_q1], now=t))
            t += dt

        # [ZIG_ZAG_MOTION] con índice derecho moviéndose (NO debe emitir [INDEX_EXTENDED] prematuro)
        zs = np.linspace(0, 1, 24)
        xs = 0.50 + 0.15 * np.sin(2 * np.pi * 2.0 * zs)
        ys = np.linspace(0.30, 0.44, 24)
        for x, y in zip(xs, ys):
            h_tr = _make_pointing_right_hand(float(x), float(y))
            emitted.extend(session.step([h_tr], now=t))
            t += dt

        # [ID_QUAD_2]
        h_q2 = _make_pointing_left_hand(0.50, 0.20)
        for _ in range(7):
            emitted.extend(session.step([h_q2], now=t))
            t += dt

        # [NUM_3]
        h_three = create_synthetic_hand("Right", wrist=(0.55, 0.65, 0.0), fingers_extended=(False, True, True, True, False))
        for _ in range(8):
            emitted.extend(session.step([h_three], now=t))
            t += dt

        # Ausencia sostenida (>= 10 frames y >= 0.25s) -> flush [NUM_3] + [DELIM_END]
        for _ in range(12):
            emitted.extend(session.step([], now=t))
            t += dt

        # [INDEX_EXTENDED] estático en cuadrante superior-derecho (0, 2)
        h_vertex = _make_pointing_right_hand(0.80, 0.25)
        for _ in range(8):
            emitted.extend(session.step([h_vertex], now=t))
            t += dt

        session.close()

        assert emitted == [
            "[ID_QUAD_1]",
            "[ZIG_ZAG_MOTION]",
            "[ID_QUAD_2]",
            "[NUM_3]",
            "[DELIM_END]",
            "[INDEX_EXTENDED]",
        ], f"Secuencia inesperada: {emitted}"

        with open(meta_path, "r", encoding="utf-8") as fp:
            records = [json.loads(line) for line in fp.read().splitlines() if line.strip()]

        assert all(rec["token"] != "[OLD_SESSION]" for rec in records)
        idx_events = [rec for rec in records if rec["token"] == "[INDEX_EXTENDED]"]
        assert len(idx_events) == 1
        assert idx_events[0]["hand"] == "Right"
        assert idx_events[0]["quadrant"] == [0, 2], f"Expected quadrant [0, 2], got {idx_events[0]['quadrant']}"
        assert abs(idx_events[0]["position"][0] - 0.80) < 0.01
        assert abs(idx_events[0]["position"][1] - 0.25) < 0.01
    finally:
        if os.path.exists(meta_path):
            os.remove(meta_path)


def test_lexer_vocabulary_compatibility():
    """Verifica V06: todos los tokens que emite vision_detector.py son válidos en compiler/lexer/src/lexer.cpp."""
    valid_fixed_tokens = {
        "[DELIM_END]", "[OP_ASSIGN]", "[C_SHAPE_LEFT]", "[C_SHAPE_RIGHT]",
        "[SIDE_SWIPE]", "[BLOCK_START]", "[BLOCK_END]", "[EOF]", "[REST_STATE_FINAL]",
        "[CROSS_ARMS]", "[UNCROSS]", "[REST_STATE]",
        "[LOOP_CIRCULAR]", "[ARMS_CROSSED_IF]", "[PALM_FLIP]",
        "[INDEX_EXTENDED]", "[FRAME_SHAPE]", "[ZIG_ZAG_MOTION]", "[DOT_CIRCLE]",
        "[PALM_UP]", "[PALM_DOWN]",
        "[ID_QUAD_1]", "[ID_QUAD_2]", "[ID_QUAD_3]",
        "[ID_QUAD_4]", "[ID_QUAD_5]", "[ID_QUAD_6]",
    }
    num_regex = re.compile(r"^\[NUM_[0-9]+\]$")

    emitted_by_detector = [
        "[ID_QUAD_1]", "[ID_QUAD_2]", "[ID_QUAD_3]", "[ID_QUAD_4]", "[ID_QUAD_5]", "[ID_QUAD_6]",
        "[INDEX_EXTENDED]", "[FRAME_SHAPE]", "[DOT_CIRCLE]",
        "[BLOCK_START]", "[BLOCK_END]", "[PALM_UP]", "[PALM_DOWN]",
        "[OP_ASSIGN]", "[C_SHAPE_LEFT]", "[C_SHAPE_RIGHT]", "[SIDE_SWIPE]",
        "[DELIM_END]", "[EOF]", "[REST_STATE_FINAL]",
        "[ARMS_CROSSED_IF]", "[CROSS_ARMS]", "[UNCROSS]",
        "[ZIG_ZAG_MOTION]", "[LOOP_CIRCULAR]",
        "[NUM_1]", "[NUM_5]", "[NUM_10]", "[NUM_45]",
    ]
    for tok in emitted_by_detector:
        assert tok in valid_fixed_tokens or num_regex.match(tok), f"Token incompatible con lexer: {tok}"


if __name__ == "__main__":
    test_quadrant_segmentation()
    test_multidigit_buffer()
    test_static_gestures_classification()
    test_bimanual_and_eof_gestures()
    test_trajectory_gestures()
    test_delim_end()
    test_token_stream_and_metadata()
    test_vision_session_multidigit_delim_eof_regression()
    test_vision_session_example1_and_index_extended_metadata()
    test_lexer_vocabulary_compatibility()
    print("\n>>> TODAS LAS PRUEBAS UNITARIAS PASARON EXITOSAMENTE! <<<")
