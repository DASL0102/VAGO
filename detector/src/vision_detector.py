#!/usr/bin/env python3
"""
=============================================================================
PROYECTO: Visual Actions to Geometric Output (VAGO)
MÓDULO: Detector de Gestos y Generador de Tokens en Tiempo Real
ARCHIVO: vision_detector.py
TECNOLOGÍAS: Python 3.x, OpenCV, MediaPipe Hands, NumPy
=============================================================================
Este script procesa el flujo de la cámara web en tiempo real, reconoce la postura
y movimiento de las manos inspirados en HamNoSys, y emite la secuencia de tokens
correspondiente entre corchetes (ej. [ID_QUAD_1], [ZIG_ZAG_MOTION], [NUM_45],
[BLOCK_START], [BLOCK_END], [DELIM_END], [EOF]) directamente a sys.stdout con
flush=True para su consumo por el compilador en C++.

Incluye mejoras alineadas con VAGO_registro_diseno_actualizado.pdf (V01-V07, L07):
- V01: Estabilización antirrebote, emisión por flanco y cooldown en trayectorias.
- V02: Prioridad explícita para gestos bimanuales suprimiendo cuadrantes.
- V03: Acumulación multidígito segura (puño individual = reposo neutro; [DELIM_END]
       sostenido; confirmación deliberada de [EOF] sin falsos disparos).
- V04: Contrato de metadatos TokenEvent (coordenadas, tiempo, confianza) exportable
       a JSONL sin contaminar el flujo simbólico de stdout.
- V05: Separación estricta entre apuntar cuadrante (mano izquierda) y vértice
       [INDEX_EXTENDED] (mano derecha).
- V06: Frontera limpia visión/compilador basada únicamente en etiquetas simbólicas.
- V07: Desambiguación gestual entre [ARMS_CROSSED_IF] (índices cruzados en X) y
       [CROSS_ARMS] / [UNCROSS] (palmas abiertas cruzadas / separadas).
- Nuevas señas sin colisión:
  * [BLOCK_START] (abrir bloque/corchete): Cuernos / Rock (índice + meñique).
  * [BLOCK_END]   (cerrar bloque/corchete): Shaka (pulgar + meñique).
  * [EOF]         (fin deliberado de programa): Doble puño cerrado sostenido.
"""

import os
import sys
import time
import json
import argparse
import urllib.request
from collections import deque
from dataclasses import dataclass, asdict
from typing import List, Tuple, Optional, Dict

# Suprimir logs verbosos de TensorFlow / MediaPipe C++ en stderr
os.environ["GLOG_minloglevel"] = "2"
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import cv2
import numpy as np

try:
    import mediapipe as mp
except ImportError:
    mp = None

# URL oficial del modelo de HandLandmarker de Google MediaPipe (Tasks API)
MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
MODEL_FILENAME = "hand_landmarker.task"

# =============================================================================
# CONSTANTES DE LANDMARKS DE MEDIAPIPE HANDS
# =============================================================================
WRIST = 0
THUMB_CMC = 1
THUMB_MCP = 2
THUMB_IP = 3
THUMB_TIP = 4

INDEX_MCP = 5
INDEX_PIP = 6
INDEX_DIP = 7
INDEX_TIP = 8

MIDDLE_MCP = 9
MIDDLE_PIP = 10
MIDDLE_DIP = 11
MIDDLE_TIP = 12

RING_MCP = 13
RING_PIP = 14
RING_DIP = 15
RING_TIP = 16

PINKY_MCP = 17
PINKY_PIP = 18
PINKY_DIP = 19
PINKY_TIP = 20

# Conexiones estándar del esqueleto de la mano (21 puntos)
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),                # Pulgar
    (0, 5), (5, 6), (6, 7), (7, 8),                # Índice
    (5, 9), (9, 10), (10, 11), (11, 12),           # Medio
    (9, 13), (13, 14), (14, 15), (15, 16),         # Anular
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20)  # Meñique y Palma
]

# Nombres de Cuadrantes (2 filas x 3 columnas)
QUADRANT_TOKENS = {
    (0, 0): "[ID_QUAD_1]",  # Fila superior, izquierda
    (0, 1): "[ID_QUAD_2]",  # Fila superior, centro
    (0, 2): "[ID_QUAD_3]",  # Fila superior, derecha
    (1, 0): "[ID_QUAD_4]",  # Fila inferior, izquierda
    (1, 1): "[ID_QUAD_5]",  # Fila inferior, centro
    (1, 2): "[ID_QUAD_6]",  # Fila inferior, derecha
}

EOF_TOKENS = ("[EOF]", "[REST_STATE_FINAL]")


# =============================================================================
# CONTRATO DE METADATOS DE EVENTOS DE VISIÓN (V04)
# =============================================================================
@dataclass
class TokenEvent:
    """
    Metadatos estructurados asociados a un token emitido (V04).
    Permite transportar coordenadas exactas, marca de tiempo y confianza
    sin codificarlos dentro del lexema simbólico entregado al lexer.
    """
    token: str
    timestamp: float
    hand: str = "None"  # "Left", "Right", "Both", "None"
    confidence: float = 1.0
    position: Optional[Tuple[float, float]] = None
    quadrant: Optional[Tuple[int, int]] = None

    def to_json(self) -> str:
        payload = asdict(self)
        if payload["position"] is not None:
            payload["position"] = [
                round(float(payload["position"][0]), 4),
                round(float(payload["position"][1]), 4),
            ]
        if payload["quadrant"] is not None:
            payload["quadrant"] = [int(payload["quadrant"][0]), int(payload["quadrant"][1])]
        payload["confidence"] = round(float(payload["confidence"]), 4)
        payload["timestamp"] = round(float(payload["timestamp"]), 4)
        return json.dumps(payload, ensure_ascii=True)


# =============================================================================
# ESTRUCTURA DE DATOS PARA UNA MANO DETECTADA
# =============================================================================
class DetectedHand:
    """Encapsula los landmarks, etiquetas, confianza y propiedades calculadas de una mano."""
    def __init__(
        self,
        label: str,
        landmarks: np.ndarray,
        frame_w: int,
        frame_h: int,
        confidence: float = 1.0
    ):
        self.label = label  # 'Left' (No dominante) o 'Right' (Dominante)
        self.confidence = float(confidence)
        self.norm_landmarks = landmarks  # Matriz (21, 3) normalizada [0, 1]
        self.pixel_landmarks = np.zeros((21, 2), dtype=np.int32)
        self.pixel_landmarks[:, 0] = np.clip(landmarks[:, 0] * frame_w, 0, frame_w - 1).astype(np.int32)
        self.pixel_landmarks[:, 1] = np.clip(landmarks[:, 1] * frame_h, 0, frame_h - 1).astype(np.int32)

        # Escala de la palma (2D para inmunidad al ruido de profundidad Z)
        self.palm_scale = max(float(np.linalg.norm(landmarks[WRIST, :2] - landmarks[MIDDLE_MCP, :2])), 0.001)

        # Vector normal a la palma 3D (orientado hacia afuera de la palma en vista espejo)
        v1 = landmarks[INDEX_MCP] - landmarks[WRIST]
        v2 = landmarks[PINKY_MCP] - landmarks[WRIST]
        normal = np.cross(v2, v1) if label == "Right" else np.cross(v1, v2)
        norm_mag = np.linalg.norm(normal)
        self.palm_normal = normal / (norm_mag + 1e-7)


# =============================================================================
# ENCAPSULADOR DE MEDIAPIPE (Tasks API y Legacy API) CON SUAVIZADO TEMPORAL
# =============================================================================
class HandTracker:
    """
    Rastreador de manos compatible de forma transparente con:
    1) MediaPipe Tasks HandLandmarker (MediaPipe >= 0.10.14+)
    2) MediaPipe Solutions Hands (MediaPipe legacy)
    Incluye filtrado exponencial adaptativo (EMA) para reducir el temblor de landmarks
    y asignación espacial/anatómica estable de mano izquierda y derecha.
    """
    def __init__(self, max_hands: int = 2, min_detection_conf: float = 0.5, min_track_conf: float = 0.5):
        if mp is None:
            raise RuntimeError(
                "MediaPipe no está instalado. Ejecuta 'pip install -r detector/requirements.txt'."
            )

        self.max_hands = max_hands
        self.min_detection_conf = min_detection_conf
        self.min_track_conf = min_track_conf
        self.use_tasks = False
        self.detector = None
        self._prev_smoothed: Dict[str, np.ndarray] = {}
        self._prev_wrist_pos: Dict[str, np.ndarray] = {}

        if hasattr(mp, "solutions") and hasattr(mp.solutions, "hands"):
            self.mp_hands = mp.solutions.hands.Hands(
                static_image_mode=False,
                max_num_hands=max_hands,
                min_detection_confidence=min_detection_conf,
                min_tracking_confidence=min_track_conf
            )
            self.use_tasks = False
        else:
            self._init_tasks_api()
            self.use_tasks = True

    def _init_tasks_api(self):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        model_path = os.path.join(os.path.dirname(script_dir), "models", MODEL_FILENAME)

        if not os.path.exists(model_path):
            sys.stderr.write(f"[INFO] Descargando modelo MediaPipe HandLandmarker a {model_path}...\n")
            sys.stderr.flush()
            try:
                urllib.request.urlretrieve(MODEL_URL, model_path)
                sys.stderr.write("[INFO] Descarga completada con éxito.\n")
                sys.stderr.flush()
            except Exception as e:
                sys.stderr.write(f"[ERROR] Error al descargar modelo MediaPipe: {e}\n")
                sys.stderr.flush()
                raise

        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision

        base_options = python.BaseOptions(model_asset_path=model_path)
        options = vision.HandLandmarkerOptions(
            base_options=base_options,
            running_mode=vision.RunningMode.IMAGE,
            num_hands=self.max_hands,
            min_hand_detection_confidence=self.min_detection_conf,
            min_tracking_confidence=self.min_track_conf
        )
        self.detector = vision.HandLandmarker.create_from_options(options)

    def _smooth_landmarks(self, label: str, lms: np.ndarray) -> np.ndarray:
        """Aplica suavizado exponencial adaptativo (EMA) para eliminar jitter sin añadir latencia."""
        wrist_xy = lms[WRIST, :2]
        if label in self._prev_smoothed and label in self._prev_wrist_pos:
            dist = float(np.linalg.norm(wrist_xy - self._prev_wrist_pos[label]))
            if dist < 0.18:
                alpha = 0.82 if dist > 0.025 else 0.50
                smoothed = alpha * lms + (1.0 - alpha) * self._prev_smoothed[label]
                self._prev_smoothed[label] = smoothed
                self._prev_wrist_pos[label] = wrist_xy
                return smoothed

        self._prev_smoothed[label] = lms.copy()
        self._prev_wrist_pos[label] = wrist_xy.copy()
        return lms

    def process(self, rgb_frame: np.ndarray, is_mirrored: bool = True) -> List[DetectedHand]:
        """Procesa un fotograma RGB y retorna lista de DetectedHand con roles estabilizados."""
        h, w, _ = rgb_frame.shape
        raw_detections: List[Tuple[str, float, np.ndarray]] = []

        if not self.use_tasks:
            results = self.mp_hands.process(rgb_frame)
            if results and results.multi_hand_landmarks:
                for idx, hand_lms in enumerate(results.multi_hand_landmarks):
                    label = "Right"
                    score = 0.8
                    if results.multi_handedness and idx < len(results.multi_handedness):
                        cls_info = results.multi_handedness[idx].classification[0]
                        raw_label = cls_info.label
                        score = float(cls_info.score)
                        label = ("Left" if raw_label == "Right" else "Right") if is_mirrored else raw_label

                    lms_array = np.array([[lm.x, lm.y, lm.z] for lm in hand_lms.landmark], dtype=np.float32)
                    raw_detections.append((label, score, lms_array))
        else:
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
            results = self.detector.detect(mp_image)
            if results and results.hand_landmarks:
                for idx, hand_lms in enumerate(results.hand_landmarks):
                    label = "Right"
                    score = 0.8
                    if results.handedness and idx < len(results.handedness):
                        cat = results.handedness[idx][0]
                        raw_label = cat.category_name
                        score = float(cat.score)
                        label = ("Left" if raw_label == "Right" else "Right") if is_mirrored else raw_label

                    lms_array = np.array([[lm.x, lm.y, lm.z] for lm in hand_lms], dtype=np.float32)
                    raw_detections.append((label, score, lms_array))

        if not raw_detections:
            self._prev_smoothed.clear()
            self._prev_wrist_pos.clear()
            return []

        detected_hands: List[DetectedHand] = []

        if len(raw_detections) >= 2:
            sorted_dets = sorted(raw_detections[:2], key=lambda item: float(item[2][WRIST, 0]))
            left_role = "Left" if is_mirrored else "Right"
            right_role = "Right" if is_mirrored else "Left"
            lms_left = self._smooth_landmarks(left_role, sorted_dets[0][2])
            lms_right = self._smooth_landmarks(right_role, sorted_dets[1][2])
            detected_hands.append(DetectedHand(left_role, lms_left, w, h, confidence=sorted_dets[0][1]))
            detected_hands.append(DetectedHand(right_role, lms_right, w, h, confidence=sorted_dets[1][1]))
        else:
            label, score, lms = raw_detections[0]
            wrist_xy = lms[WRIST, :2]
            for prev_label, prev_pos in self._prev_wrist_pos.items():
                if float(np.linalg.norm(wrist_xy - prev_pos)) < 0.12 and score < 0.88:
                    label = prev_label
                    break
            other_label = "Left" if label == "Right" else "Right"
            self._prev_smoothed.pop(other_label, None)
            self._prev_wrist_pos.pop(other_label, None)
            lms_smooth = self._smooth_landmarks(label, lms)
            detected_hands.append(DetectedHand(label, lms_smooth, w, h, confidence=score))

        return detected_hands

    def close(self):
        """Cierra el detector de forma segura y limpia recursos."""
        try:
            if self.use_tasks and self.detector is not None:
                self.detector.close()
                self.detector = None
            elif hasattr(self, "mp_hands") and self.mp_hands is not None:
                self.mp_hands.close()
                self.mp_hands = None
        except Exception:
            pass


# =============================================================================
# GESTOR DE SEGMENTACIÓN ESPACIAL (CUADRANTES) (V01, V02, V05)
# =============================================================================
class QuadrantManager:
    """
    Gestiona la división espacial en 6 cuadrantes (2 filas x 3 columnas)
    y el reconocimiento de la posición de la mano no dominante (izquierda).

    Mejoras V01/V02/V05:
    - Exige postura de señalamiento con el índice (evita emitir cuadrantes al
      levantar la mano izquierda para gestos bimanuales o puños de [EOF]).
    - Permite supresión explícita mientras haya un gesto bimanual activo.
    - Reinicia la selección tras ausencia sostenida o al cerrar instrucción,
      permitiendo volver a seleccionar el mismo cuadrante en nuevas sentencias.
    """
    def __init__(self, debounce_frames: int = 6, require_pointing: bool = True):
        self.debounce_frames = debounce_frames
        self.require_pointing = require_pointing
        self.candidate_quad: Optional[str] = None
        self.candidate_counter: int = 0
        self.current_quad: Optional[str] = None
        self.active_grid_pos: Optional[Tuple[int, int]] = None
        self.last_position: Optional[Tuple[float, float]] = None
        self._absent_counter: int = 0

    def reset(self):
        """Limpia el estado de selección (al finalizar instrucción o programa)."""
        self.candidate_quad = None
        self.candidate_counter = 0
        self.current_quad = None
        self.active_grid_pos = None
        self._absent_counter = 0

    @staticmethod
    def point_to_quadrant(x: float, y: float) -> Tuple[int, int]:
        """Mapea una coordenada visual normalizada [0, 1] a su celda (fila, col) 2x3."""
        row = 0 if y < 0.5 else 1
        col = 0 if x < (1.0 / 3.0) else (1 if x < (2.0 / 3.0) else 2)
        return (row, col)

    @staticmethod
    def _is_pointing_hand(hand: DetectedHand) -> bool:
        """Verifica que la mano izquierda esté señalando con el dedo índice (V05)."""
        _, states = GestureClassifier.count_extended_fingers(hand)
        _, idx_ext, mid_ext, ring_ext, pinky_ext = states
        return bool(idx_ext and not mid_ext and not ring_ext and not pinky_ext)

    def update(self, left_hand: Optional[DetectedHand], suppress: bool = False) -> Optional[str]:
        """
        Determina el cuadrante en base al landmark[8] (índice) de la mano izquierda.
        Retorna el token [ID_QUAD_X] únicamente cuando un nuevo cuadrante se estabiliza.
        """
        if suppress:
            self.candidate_quad = None
            self.candidate_counter = 0
            return None

        if left_hand is None:
            self.candidate_quad = None
            self.candidate_counter = 0
            self.active_grid_pos = None
            self._absent_counter += 1
            if self._absent_counter >= self.debounce_frames:
                self.current_quad = None
            return None

        self._absent_counter = 0

        if self.require_pointing and not self._is_pointing_hand(left_hand):
            self.candidate_quad = None
            self.candidate_counter = 0
            self.active_grid_pos = None
            return None

        # Coordenadas normalizadas del dedo índice
        idx_tip = left_hand.norm_landmarks[INDEX_TIP]
        x, y = float(idx_tip[0]), float(idx_tip[1])
        self.last_position = (x, y)

        row, col = self.point_to_quadrant(x, y)

        self.active_grid_pos = (row, col)
        quad_token = QUADRANT_TOKENS.get((row, col), None)

        if quad_token == self.candidate_quad:
            self.candidate_counter += 1
        else:
            self.candidate_quad = quad_token
            self.candidate_counter = 1

        if self.candidate_counter >= self.debounce_frames:
            if self.candidate_quad != self.current_quad:
                self.current_quad = self.candidate_quad
                return self.current_quad

        return None


# =============================================================================
# BUFFER TEMPORAL DE MULTIDÍGITOS (V03)
# =============================================================================
class MultidigitBuffer:
    """
    Maneja la detección y concatenación de dígitos del 1 al 10.
    Si se realiza un número, luego reposo ([REST_STATE], p. ej. puño individual)
    por < timeout_sec, y otro número, los concatena (ej. 4 y luego 5 -> [NUM_45]).
    Si transcurre >= timeout_sec en reposo, o llega un token no numérico,
    emite el token consolidado. Nunca emite [REST_STATE] ni dispara [EOF].
    """
    def __init__(self, timeout_sec: float = 1.0):
        self.timeout_sec = timeout_sec
        self.digits: List[int] = []
        self.last_digit_time: float = 0.0
        self.in_rest_window: bool = False
        self.last_hand: str = "Right"
        self.last_confidence: float = 1.0
        self.last_position: Optional[Tuple[float, float]] = None

    def push_digit(
        self,
        digit: int,
        hand: str = "Right",
        confidence: float = 1.0,
        position: Optional[Tuple[float, float]] = None,
        now: Optional[float] = None
    ):
        """Agrega un dígito detectado al buffer."""
        ts = time.time() if now is None else now
        self.digits.append(digit)
        self.last_digit_time = ts
        self.in_rest_window = False
        self.last_hand = hand
        self.last_confidence = confidence
        self.last_position = position

    def enter_rest(self, now: Optional[float] = None):
        """Notifica que el sistema entró en estado de reposo neutro."""
        if self.digits and not self.in_rest_window:
            self.in_rest_window = True
            self.last_digit_time = time.time() if now is None else now

    def check_timeout(self, now: Optional[float] = None) -> Optional[str]:
        """Verifica si expiró el tiempo de concatenación de dígitos."""
        if self.digits and self.in_rest_window:
            ts = time.time() if now is None else now
            if ts - self.last_digit_time >= self.timeout_sec:
                return self.flush()
        return None

    def flush(self) -> Optional[str]:
        """Consolida y vacía el buffer, retornando el token de número."""
        if not self.digits:
            return None
        concatenated_str = "".join(str(d) for d in self.digits)
        token = f"[NUM_{concatenated_str}]"
        self.digits.clear()
        self.in_rest_window = False
        return token

    def is_active(self) -> bool:
        return len(self.digits) > 0

    def get_preview(self, now: Optional[float] = None) -> str:
        if not self.digits:
            return ""
        ts = time.time() if now is None else now
        elapsed = ts - self.last_digit_time if self.in_rest_window else 0.0
        remaining = max(0.0, self.timeout_sec - elapsed)
        digits_str = "".join(str(d) for d in self.digits)
        return f"NUM_{digits_str} ({remaining:.1f}s)"


# =============================================================================
# CLASIFICADOR DE GESTOS Y TRAYECTORIAS DINÁMICAS (V01-V03, V05, V07, L07)
# =============================================================================
class GestureClassifier:
    """
    Clasificador de gestos estáticos, bimanuales, cinemáticos y de trayectoria
    basado en las especificaciones del sistema VAGO y el registro de diseño.

    Jerarquía de prioridades (V02):
    1. Ausencia/descenso sostenido de manos -> [DELIM_END] (V03).
    2. Gestos bimanuales -> [EOF], [ARMS_CROSSED_IF], [CROSS_ARMS], [UNCROSS],
       [FRAME_SHAPE], [NUM_6]..[NUM_10].
    3. Gestos unimanuales de mano derecha -> [SIDE_SWIPE], [DOT_CIRCLE],
       [OP_ASSIGN], [BLOCK_START] (Cuernos), [BLOCK_END] (Shaka), [FRAME_SHAPE],
       [INDEX_EXTENDED], [PALM_UP]/[PALM_DOWN], [C_SHAPE_LEFT]/[C_SHAPE_RIGHT],
       [REST_STATE] (puño neutro), [NUM_1]..[NUM_5].
    """
    def __init__(
        self,
        trajectory_len: int = 25,
        delim_end_frames: int = 10,
        dynamic_cooldown_sec: float = 0.6,
        eof_token: str = "[EOF]",
        delim_end_sec: Optional[float] = None
    ):
        if eof_token not in EOF_TOKENS:
            raise ValueError(f"eof_token inválido: {eof_token}. Usa uno de {EOF_TOKENS}.")

        # Cola circular de posiciones históricas del índice para gestos dinámicos
        self.trajectory: deque = deque(maxlen=trajectory_len)
        self.timestamps: deque = deque(maxlen=trajectory_len)

        # Historial de velocidad lateral para [SIDE_SWIPE]
        self.swipe_history: deque = deque(maxlen=8)

        # Anti-rebote y cooldown (V01, V08)
        self.debounce_frames = 6
        self.delim_end_frames = delim_end_frames
        self.delim_end_sec = delim_end_sec
        self.dynamic_cooldown_sec = dynamic_cooldown_sec
        self.last_dynamic_time: float = 0.0
        self.eof_token: str = eof_token

        # Estado de comentarios y prioridad bimanual (V02, V07)
        self.in_comment: bool = False
        self.is_bimanual_active: bool = False

        # Seguimiento de manos presentes para [DELIM_END] (V03)
        self.had_hands_active: bool = False
        self.hands_absent_counter: int = 0
        self.hands_absent_since: Optional[float] = None

    def clear_trajectory(self):
        """Limpia el historial de trayectoria dinámica (V01/V03)."""
        self.trajectory.clear()
        self.timestamps.clear()

    @staticmethod
    def _is_hand_elevated(hand: Optional[DetectedHand], y_threshold: float = 0.85) -> bool:
        """Retorna True si la mano está presente y elevada por encima del umbral de reposo."""
        if hand is None:
            return False
        return float(np.mean(hand.norm_landmarks[:, 1])) < y_threshold

    @classmethod
    def is_valid_trajectory_posture(cls, right_hand: Optional[DetectedHand]) -> bool:
        """
        Retorna True solo si la mano derecha está en una postura válida de trazado
        (elevada, índice extendido, sin puño cerrado, sin conteo multifinger ni pellizco).
        """
        if not cls._is_hand_elevated(right_hand):
            return False
        assert right_hand is not None
        ext_count, states = cls.count_extended_fingers(right_hand)
        if cls._is_closed_fist(right_hand, ext_count):
            return False
        _, idx_ext, mid_ext, ring_ext, pinky_ext = states
        if not (idx_ext and not mid_ext and not ring_ext and not pinky_ext):
            return False
        lms = right_hand.norm_landmarks
        d_thumb_idx = float(np.linalg.norm(lms[THUMB_TIP] - lms[INDEX_TIP]))
        if d_thumb_idx < 0.40 * right_hand.palm_scale:
            return False
        return True

    def is_tracing_motion(self) -> bool:
        """Indica si el índice en postura de trazado está desplazándose activamente."""
        if len(self.trajectory) < 3:
            return False
        recent = np.array(list(self.trajectory)[-6:], dtype=np.float32)
        span = float(np.hypot(
            np.max(recent[:, 0]) - np.min(recent[:, 0]),
            np.max(recent[:, 1]) - np.min(recent[:, 1])
        ))
        step_dists = np.hypot(np.diff(recent[:, 0]), np.diff(recent[:, 1]))
        avg_step = float(np.mean(step_dists)) if len(step_dists) > 0 else 0.0
        return span > 0.035 or avg_step > 0.010

    @staticmethod
    def _is_finger_extended(lms: np.ndarray, tip_idx: int, pip_idx: int, mcp_idx: int, palm_scale: float) -> bool:
        """Determina si un dedo (índice, medio, anular o meñique) está extendido con tolerancias naturales."""
        d_tip_wrist = np.linalg.norm(lms[tip_idx] - lms[WRIST])
        d_pip_wrist = np.linalg.norm(lms[pip_idx] - lms[WRIST])
        d_tip_mcp = np.linalg.norm(lms[tip_idx] - lms[mcp_idx])

        v1 = lms[pip_idx] - lms[mcp_idx]
        v2 = lms[tip_idx] - lms[pip_idx]
        cos_angle = np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-7)

        return bool(d_tip_wrist > d_pip_wrist * 1.05 and d_tip_mcp > 0.60 * palm_scale and cos_angle > 0.40)

    @staticmethod
    def _is_thumb_extended(lms: np.ndarray, palm_scale: float) -> bool:
        """Determina si el pulgar está extendido y separado de la palma."""
        d_tip_pinky_mcp = np.linalg.norm(lms[THUMB_TIP] - lms[PINKY_MCP])
        d_tip_index_mcp = np.linalg.norm(lms[THUMB_TIP] - lms[INDEX_MCP])
        d_tip_wrist = np.linalg.norm(lms[THUMB_TIP] - lms[WRIST])
        d_cmc_wrist = np.linalg.norm(lms[THUMB_CMC] - lms[WRIST])
        return bool(
            d_tip_pinky_mcp > 0.85 * palm_scale
            and d_tip_index_mcp > 0.38 * palm_scale
            and d_tip_wrist > d_cmc_wrist * 1.10
        )

    @classmethod
    def count_extended_fingers(cls, hand: DetectedHand) -> Tuple[int, List[bool]]:
        """Cuenta el número de dedos extendidos en una mano dada."""
        lms = hand.norm_landmarks
        ps = hand.palm_scale
        thumb = cls._is_thumb_extended(lms, ps)
        index = cls._is_finger_extended(lms, INDEX_TIP, INDEX_PIP, INDEX_MCP, ps)
        middle = cls._is_finger_extended(lms, MIDDLE_TIP, MIDDLE_PIP, MIDDLE_MCP, ps)
        ring = cls._is_finger_extended(lms, RING_TIP, RING_PIP, RING_MCP, ps)
        pinky = cls._is_finger_extended(lms, PINKY_TIP, PINKY_PIP, PINKY_MCP, ps)

        states = [thumb, index, middle, ring, pinky]
        return sum(states), states

    @staticmethod
    def _max_finger_tip_to_wrist(hand: DetectedHand) -> float:
        lms = hand.norm_landmarks
        return float(max(
            np.linalg.norm(lms[idx] - lms[WRIST])
            for idx in (INDEX_TIP, MIDDLE_TIP, RING_TIP, PINKY_TIP)
        ))

    @classmethod
    def _is_closed_fist(cls, hand: DetectedHand, ext_count: int) -> bool:
        """Retorna True si la mano forma un puño cerrado compacto."""
        if ext_count != 0:
            return False
        return cls._max_finger_tip_to_wrist(hand) < 1.25 * hand.palm_scale

    @staticmethod
    def _segments_intersect_2d(
        p1: np.ndarray, p2: np.ndarray, p3: np.ndarray, p4: np.ndarray
    ) -> bool:
        """Verifica si dos segmentos 2D (p1-p2 y p3-p4) se cruzan."""
        def orient(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
            return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

        o1 = orient(p1, p2, p3)
        o2 = orient(p1, p2, p4)
        o3 = orient(p3, p4, p1)
        o4 = orient(p3, p4, p2)
        return (o1 * o2 < 0.0) and (o3 * o4 < 0.0)

    @staticmethod
    def _is_non_counting_shape(states: List[bool], lms: np.ndarray, ps: float) -> bool:
        """Detecta posturas de comando que no deben confundirse con conteo bimanual."""
        thumb_ext, idx_ext, mid_ext, ring_ext, pinky_ext = states
        d_thumb_idx = float(np.linalg.norm(lms[THUMB_TIP] - lms[INDEX_TIP]))
        # [BLOCK_START] (Cuernos / Rock)
        if idx_ext and pinky_ext and not mid_ext and not ring_ext:
            return True
        # [BLOCK_END] (Shaka)
        if thumb_ext and pinky_ext and not idx_ext and not mid_ext and not ring_ext and d_thumb_idx > 0.45 * ps:
            return True
        # [DOT_CIRCLE] / [OP_ASSIGN]
        if d_thumb_idx < 0.40 * ps:
            return True
        return False

    def classify_static_and_kinematic(
        self,
        right_hand: Optional[DetectedHand],
        left_hand: Optional[DetectedHand],
        now: Optional[float] = None
    ) -> Tuple[str, Optional[int]]:
        """
        Clasifica la postura estática actual, bimanual o gesto cinemático de acción.
        Retorna (token_gesture, digit_value_if_numeric).
        """
        ts = time.time() if now is None else now
        self.is_bimanual_active = False

        # 0. Evaluación de ausencia o descenso sostenido de manos ([DELIM_END] — V03)
        present_hands = [h for h in (right_hand, left_hand) if h is not None]
        right_elevated = self._is_hand_elevated(right_hand)
        left_elevated = self._is_hand_elevated(left_hand)
        all_hands_low = not (right_elevated or left_elevated)

        if all_hands_low and self.had_hands_active:
            self.hands_absent_counter += 1
            if self.hands_absent_since is None:
                self.hands_absent_since = ts
            frames_ready = self.hands_absent_counter >= self.delim_end_frames
            time_ready = (
                self.delim_end_sec is None
                or (ts - self.hands_absent_since) >= self.delim_end_sec
            )
            if frames_ready and time_ready:
                self.had_hands_active = False
                self.hands_absent_counter = 0
                self.hands_absent_since = None
                return "[DELIM_END]", None
            return "[REST_STATE]", None

        if present_hands and not all_hands_low:
            self.had_hands_active = True
            self.hands_absent_counter = 0
            self.hands_absent_since = None

        # =====================================================================
        # PRIORIDAD 1: GESTOS BIMANUALES (V02, V07, L07)
        # Exige explícitamente que AMBAS manos estén elevadas (y < 0.85).
        # =====================================================================
        if right_elevated and left_elevated and right_hand is not None and left_hand is not None:
            r_lms = right_hand.norm_landmarks
            l_lms = left_hand.norm_landmarks
            r_count, r_states = self.count_extended_fingers(right_hand)
            l_count, l_states = self.count_extended_fingers(left_hand)
            avg_ps = (right_hand.palm_scale + left_hand.palm_scale) / 2.0
            palm_dist = float(np.linalg.norm(r_lms[MIDDLE_MCP, :2] - l_lms[MIDDLE_MCP, :2]))

            # 1a. Fin deliberado de programa: Doble Puño Cerrado -> [EOF] / [REST_STATE_FINAL]
            if self._is_closed_fist(right_hand, r_count) and self._is_closed_fist(left_hand, l_count):
                self.is_bimanual_active = True
                return self.eof_token, None

            # 1b. Condicional IF (V07): Índices cruzados en X -> [ARMS_CROSSED_IF]
            r_idx_only = r_states[1] and not r_states[2] and not r_states[3] and not r_states[4]
            l_idx_only = l_states[1] and not l_states[2] and not l_states[3] and not l_states[4]
            if r_idx_only and l_idx_only:
                crossed = self._segments_intersect_2d(
                    r_lms[INDEX_MCP, :2], r_lms[INDEX_TIP, :2],
                    l_lms[INDEX_MCP, :2], l_lms[INDEX_TIP, :2]
                )
                tip_dist = float(np.linalg.norm(r_lms[INDEX_TIP, :2] - l_lms[INDEX_TIP, :2]))
                pip_dist = float(np.linalg.norm(r_lms[INDEX_PIP, :2] - l_lms[INDEX_PIP, :2]))
                if crossed or tip_dist < 0.60 * avg_ps or pip_dist < 0.65 * avg_ps:
                    self.is_bimanual_active = True
                    return "[ARMS_CROSSED_IF]", None

            # 1c. Inicio de comentario (V07): Palmas abiertas superpuestas/cruzadas -> [CROSS_ARMS]
            if not self.in_comment and r_count >= 4 and l_count >= 4 and palm_dist < 0.95 * avg_ps:
                self.is_bimanual_active = True
                return "[CROSS_ARMS]", None

            # 1d. Fin de comentario (V07 + L05): Separar palmas abiertas estando en comentario -> [UNCROSS]
            if self.in_comment and r_count >= 4 and l_count >= 4 and palm_dist > 2.0 * avg_ps:
                self.is_bimanual_active = True
                return "[UNCROSS]", None

            # 1e. Marco Bimanual -> [FRAME_SHAPE]
            if r_states[0] and r_states[1] and l_states[0] and l_states[1]:
                dist_cross1 = float(np.linalg.norm(r_lms[INDEX_TIP] - l_lms[THUMB_TIP]))
                dist_cross2 = float(np.linalg.norm(l_lms[INDEX_TIP] - r_lms[THUMB_TIP]))
                if dist_cross1 < 0.9 * avg_ps and dist_cross2 < 0.9 * avg_ps:
                    self.is_bimanual_active = True
                    return "[FRAME_SHAPE]", None

            # 1f. Conteo bimanual para números del 6 al 10
            total_fingers = r_count + l_count
            if (
                r_count >= 1
                and l_count >= 1
                and 6 <= total_fingers <= 10
                and palm_dist >= 0.95 * avg_ps
                and not self._is_non_counting_shape(r_states, r_lms, right_hand.palm_scale)
                and not self._is_non_counting_shape(l_states, l_lms, left_hand.palm_scale)
            ):
                self.is_bimanual_active = True
                return f"[NUM_{total_fingers}]", total_fingers

        # =====================================================================
        # PRIORIDAD 3: ACCIONES UNIMANUALES EN MANO DOMINANTE (DERECHA)
        # =====================================================================
        if not right_elevated or right_hand is None:
            return "[REST_STATE]", None

        lms = right_hand.norm_landmarks
        ps = right_hand.palm_scale
        ext_count, states = self.count_extended_fingers(right_hand)
        thumb_ext, idx_ext, mid_ext, ring_ext, pinky_ext = states

        # 1. Separador: Deslizamiento lateral rápido ([SIDE_SWIPE]) con cooldown (V01)
        # No se evalúa en postura de índice extendido para no interferir con [ZIG_ZAG_MOTION]/[LOOP_CIRCULAR].
        if self.is_valid_trajectory_posture(right_hand):
            self.swipe_history.clear()
        else:
            curr_x = float(lms[INDEX_MCP, 0])
            curr_y = float(lms[INDEX_MCP, 1])
            self.swipe_history.append((curr_x, curr_y, ts))
            if len(self.swipe_history) >= 4 and (ts - self.last_dynamic_time >= self.dynamic_cooldown_sec):
                dx = self.swipe_history[-1][0] - self.swipe_history[0][0]
                dy = self.swipe_history[-1][1] - self.swipe_history[0][1]
                dt = max(self.swipe_history[-1][2] - self.swipe_history[0][2], 0.001)
                vx = abs(dx) / dt
                if abs(dx) > 0.16 and abs(dx) > 1.6 * abs(dy) and vx > 0.6:
                    self.swipe_history.clear()
                    self.last_dynamic_time = ts
                    return "[SIDE_SWIPE]", None

        # 2. Puño cerrado individual -> Estado de reposo neutro [REST_STATE] (V03)
        # Se evalúa antes del pellizco para evitar que un puño cerrado dispare [OP_ASSIGN].
        if self._is_closed_fist(right_hand, ext_count):
            return "[REST_STATE]", None

        d_thumb_idx = float(np.linalg.norm(lms[THUMB_TIP] - lms[INDEX_TIP]))
        other_extended_count = sum([mid_ext, ring_ext, pinky_ext])

        # 3. Círculo: Forma de 'O' con índice y pulgar [DOT_CIRCLE] (OK sign)
        if d_thumb_idx < 0.40 * ps and other_extended_count >= 2:
            return "[DOT_CIRCLE]", None

        # 4. Asignación: Pellizco (pinch) [OP_ASSIGN]
        if d_thumb_idx < 0.38 * ps and other_extended_count <= 1 and not pinky_ext:
            return "[OP_ASSIGN]", None

        # 5. NUEVA SEÑA — Abrir Bloque / Corchete ({): Cuernos / Rock [BLOCK_START]
        # Índice y meñique extendidos, medio y anular flexionados (tolera pulgar libre).
        if idx_ext and pinky_ext and not mid_ext and not ring_ext:
            return "[BLOCK_START]", None

        # 6. NUEVA SEÑA — Cerrar Bloque / Corchete (}): Shaka [BLOCK_END]
        # Pulgar y meñique extendidos, índice/medio/anular flexionados.
        if thumb_ext and pinky_ext and not idx_ext and not mid_ext and not ring_ext and d_thumb_idx > 0.45 * ps:
            return "[BLOCK_END]", None

        # 7. Agrupar / Polígono: Marco 'L' unimanual [FRAME_SHAPE]
        if idx_ext and thumb_ext and not mid_ext and not ring_ext and not pinky_ext:
            v_thumb = lms[THUMB_TIP] - lms[THUMB_MCP]
            v_idx = lms[INDEX_TIP] - lms[INDEX_MCP]
            cos_th_idx = float(np.dot(v_thumb, v_idx) / (np.linalg.norm(v_thumb) * np.linalg.norm(v_idx) + 1e-7))
            angle_deg = float(np.degrees(np.arccos(np.clip(cos_th_idx, -1.0, 1.0))))
            if 55.0 <= angle_deg <= 125.0:
                return "[FRAME_SHAPE]", None

        # 8. Vértice / Punto: Dedo índice extendido en mano derecha [INDEX_EXTENDED] (V05)
        if idx_ext and not mid_ext and not ring_ext and not pinky_ext and not thumb_ext:
            return "[INDEX_EXTENDED]", None

        # 9. Modificadores de Orientación: [PALM_UP] y [PALM_DOWN]
        # Exige palma plana horizontal (medio y anular extendidos) para no colisionar con Cuernos.
        if ext_count >= 3 and mid_ext and ring_ext:
            normal_y = float(right_hand.palm_normal[1])
            if normal_y < -0.45:
                return "[PALM_UP]", None
            elif normal_y > 0.45:
                return "[PALM_DOWN]", None

        # 10. Delimitadores de Expresión: Mano en 'C' ([C_SHAPE_LEFT] y [C_SHAPE_RIGHT])
        # Los 4 dedos principales están arqueados (no estirados ni cerrados en puño compacto),
        # formando una abertura en 'C' respecto al pulgar.
        if not idx_ext and not mid_ext and not ring_ext and not pinky_ext:
            if self._max_finger_tip_to_wrist(right_hand) >= 1.25 * ps and 0.50 * ps < d_thumb_idx < 1.35 * ps:
                c_mid_x = float((lms[THUMB_TIP, 0] + lms[INDEX_TIP, 0]) / 2.0)
                wrist_x = float(lms[WRIST, 0])
                if c_mid_x < wrist_x - 0.06 * ps:
                    return "[C_SHAPE_LEFT]", None
                elif c_mid_x > wrist_x + 0.06 * ps:
                    return "[C_SHAPE_RIGHT]", None

        # 11. Dígitos 1 al 5 en mano dominante (sin colisión con [BLOCK_START])
        if 1 <= ext_count <= 5:
            return f"[NUM_{ext_count}]", ext_count

        return "[REST_STATE]", None

    def update_trajectory_gestures(
        self,
        right_hand: Optional[DetectedHand],
        allow_trajectory: bool = True,
        now: Optional[float] = None
    ) -> Optional[str]:
        """
        Analiza el historial de la trayectoria de la punta del índice para detectar:
        - [ZIG_ZAG_MOTION]: Oscilaciones horizontales repetidas en X.
        - [LOOP_CIRCULAR]: Giro circular continuo en el plano.
        Solo acumula puntos en postura válida de trazado y fuera de transiciones
        numéricas/bimanuales para evitar falsos positivos (V01/V03).
        """
        if not allow_trajectory or not self.is_valid_trajectory_posture(right_hand):
            self.clear_trajectory()
            return None

        assert right_hand is not None
        ts = time.time() if now is None else now
        if ts - self.last_dynamic_time < self.dynamic_cooldown_sec:
            return None

        idx_tip = right_hand.norm_landmarks[INDEX_TIP]
        self.trajectory.append((float(idx_tip[0]), float(idx_tip[1])))
        self.timestamps.append(ts)

        if len(self.trajectory) < 14:
            return None

        pts = np.array(self.trajectory)
        xs = pts[:, 0]
        ys = pts[:, 1]

        # 1. Detección de Zig-Zag en eje X
        kernel = np.array([0.25, 0.5, 0.25])
        smooth_x = np.convolve(xs, kernel, mode="valid")
        dx = np.diff(smooth_x)
        dx_filtered = np.where(np.abs(dx) > 0.004, dx, 0.0)
        signs = np.sign(dx_filtered)
        nonzero_signs = signs[signs != 0]

        if len(nonzero_signs) >= 3:
            sign_changes = int(np.sum(np.diff(nonzero_signs) != 0))
            total_x_span = float(np.max(xs) - np.min(xs))
            if sign_changes >= 2 and total_x_span > 0.10:
                self.clear_trajectory()
                self.last_dynamic_time = ts
                return "[ZIG_ZAG_MOTION]"

        # 2. Detección de Bucle Circular [LOOP_CIRCULAR]
        centroid_x = float(np.mean(xs))
        centroid_y = float(np.mean(ys))
        radii = np.hypot(xs - centroid_x, ys - centroid_y)
        mean_radius = float(np.mean(radii))

        if mean_radius > 0.035 and float(np.max(radii) - np.min(radii)) < 0.14:
            angles = np.arctan2(ys - centroid_y, xs - centroid_x)
            dtheta = np.diff(angles)
            dtheta = (dtheta + np.pi) % (2.0 * np.pi) - np.pi
            cumulative_angle = float(np.sum(dtheta))

            if abs(cumulative_angle) >= 1.50 * np.pi:
                self.clear_trajectory()
                self.last_dynamic_time = ts
                return "[LOOP_CIRCULAR]"

        return None


# =============================================================================
# FLUJO DE SALIDA Y ENSAMBLADOR DE TOKENS (V04, V06, L07)
# =============================================================================
class TokenStreamEmitter:
    """
    Gestiona la emisión limpia de tokens simbólicos a sys.stdout (V06) y,
    opcionalmente, escribe metadatos estructurados TokenEvent a un archivo JSONL (V04).
    """
    def __init__(self, metadata_out: Optional[str] = None, truncate_metadata: bool = False):
        self.current_instruction_tokens: List[str] = []
        self.history_instructions: deque = deque(maxlen=4)
        self.events_log: deque = deque(maxlen=64)
        mode = "w" if truncate_metadata else "a"
        self._metadata_fp = open(metadata_out, mode, encoding="utf-8") if metadata_out else None

    def emit_token(self, token: str, event: Optional[TokenEvent] = None):
        """Emite un token individual a stdout y registra metadatos si están activos."""
        if not token or token == "[REST_STATE]":
            return

        if event is None:
            event = TokenEvent(token=token, timestamp=time.time())
        self.events_log.append(event)

        if self._metadata_fp is not None:
            self._metadata_fp.write(event.to_json() + "\n")
            self._metadata_fp.flush()

        self.current_instruction_tokens.append(token)
        sys.stdout.write(f"{token} ")
        sys.stdout.flush()

        if token == "[DELIM_END]" or token in EOF_TOKENS:
            sys.stdout.write("\n")
            sys.stdout.flush()
            instruction_line = " ".join(self.current_instruction_tokens)
            self.history_instructions.append(instruction_line)
            self.current_instruction_tokens.clear()

    def has_pending_instruction(self) -> bool:
        return len(self.current_instruction_tokens) > 0

    def get_current_instruction_str(self) -> str:
        if not self.current_instruction_tokens:
            return "Esperando gestos..."
        return " ".join(self.current_instruction_tokens)

    def close(self):
        if self._metadata_fp is not None:
            self._metadata_fp.close()
            self._metadata_fp = None


# =============================================================================
# INTERFAZ GRÁFICA Y VISUALIZADOR DE ALTA ESTÉTICA
# =============================================================================
class ModernVisualizer:
    """
    Renderiza la ventana interactiva de OpenCV con estética moderna:
    - Cuadrícula espacial de 6 zonas con realimentación visual translúcida.
    - Landmarks trazados con estética limpia (verde esmeralda / dorado).
    - Rastro luminoso de trayectoria para el dedo índice.
    - Barra HUD superior con instrucción actual, gesto, confirmación EOF y buffer.
    - Barra inferior de estado con controles y guía rápida de señas nuevas.
    """
    def __init__(self):
        self.font = cv2.FONT_HERSHEY_SIMPLEX
        self.fps_queue: deque = deque(maxlen=20)
        self.last_time = time.time()

    def update_fps(self) -> float:
        now = time.time()
        dt = max(now - self.last_time, 0.001)
        self.last_time = now
        self.fps_queue.append(1.0 / dt)
        return float(np.mean(self.fps_queue))

    def draw_quadrants(
        self,
        frame: np.ndarray,
        quad_manager: QuadrantManager,
        active_pos: Optional[Tuple[int, int]]
    ):
        """Dibuja las líneas divisorias tenues y etiquetas de cada cuadrante (2x3)."""
        h, w, _ = frame.shape
        x1 = w // 3
        x2 = 2 * (w // 3)
        y_mid = h // 2

        overlay = frame.copy()

        if active_pos is not None:
            r, c = active_pos
            qx_start = 0 if c == 0 else (x1 if c == 1 else x2)
            qx_end = x1 if c == 0 else (x2 if c == 1 else w)
            qy_start = 0 if r == 0 else y_mid
            qy_end = y_mid if r == 0 else h
            cv2.rectangle(overlay, (qx_start, qy_start), (qx_end, qy_end), (40, 180, 120), -1)

        cv2.addWeighted(overlay, 0.18, frame, 0.82, 0, frame)

        grid_color = (180, 180, 180)
        cv2.line(frame, (x1, 0), (x1, h), grid_color, 1, cv2.LINE_AA)
        cv2.line(frame, (x2, 0), (x2, h), grid_color, 1, cv2.LINE_AA)
        cv2.line(frame, (0, y_mid), (w, y_mid), grid_color, 1, cv2.LINE_AA)

        labels = [
            ((0, 0), "[ID_QUAD_1]", (20, 110)),
            ((0, 1), "[ID_QUAD_2]", (x1 + 20, 110)),
            ((0, 2), "[ID_QUAD_3]", (x2 + 20, 110)),
            ((1, 0), "[ID_QUAD_4]", (20, y_mid + 40)),
            ((1, 1), "[ID_QUAD_5]", (x1 + 20, y_mid + 40)),
            ((1, 2), "[ID_QUAD_6]", (x2 + 20, y_mid + 40)),
        ]

        for pos, text, coords in labels:
            is_active = (active_pos == pos)
            color = (50, 255, 180) if is_active else (140, 160, 170)
            thickness = 2 if is_active else 1
            cv2.putText(frame, text, coords, self.font, 0.55, color, thickness, cv2.LINE_AA)

    def draw_hand_skeleton(self, frame: np.ndarray, hands: List[DetectedHand]):
        """Dibuja landmarks y conexiones con estética visual diferenciada para cada mano."""
        for hand in hands:
            pts = hand.pixel_landmarks
            is_left = (hand.label == "Left")

            bone_color = (220, 160, 40) if not is_left else (60, 200, 140)
            joint_color = (255, 230, 120) if not is_left else (120, 255, 200)

            for p1_idx, p2_idx in HAND_CONNECTIONS:
                p1 = tuple(pts[p1_idx])
                p2 = tuple(pts[p2_idx])
                cv2.line(frame, p1, p2, bone_color, 2, cv2.LINE_AA)

            for idx, pt in enumerate(pts):
                radius = 5 if idx in (INDEX_TIP, THUMB_TIP, WRIST) else 3
                cv2.circle(frame, tuple(pt), radius, joint_color, -1, cv2.LINE_AA)
                cv2.circle(frame, tuple(pt), radius + 1, (20, 20, 20), 1, cv2.LINE_AA)

            wrist_pt = pts[WRIST]
            tag = "Mano Izq (Nav)" if is_left else "Mano Der (Accion)"
            tag_color = (60, 240, 160) if is_left else (240, 180, 50)
            cv2.putText(frame, tag, (wrist_pt[0] - 40, wrist_pt[1] + 25), self.font, 0.45, tag_color, 1, cv2.LINE_AA)

    def draw_motion_trail(self, frame: np.ndarray, trajectory: deque):
        """Dibuja un rastro de luz cian degradado para la trayectoria del índice."""
        if len(trajectory) < 2:
            return

        h, w, _ = frame.shape
        n_pts = len(trajectory)

        for i in range(1, n_pts):
            p1_norm = trajectory[i - 1]
            p2_norm = trajectory[i]
            pt1 = (int(p1_norm[0] * w), int(p1_norm[1] * h))
            pt2 = (int(p2_norm[0] * w), int(p2_norm[1] * h))

            alpha = i / float(n_pts)
            thickness = max(1, int(alpha * 4))
            color = (int(255 * alpha), int(200 * alpha), int(40 * (1 - alpha)))
            cv2.line(frame, pt1, pt2, color, thickness, cv2.LINE_AA)

    def draw_hud(
        self,
        frame: np.ndarray,
        instruction_str: str,
        active_gesture: str,
        debounce_progress: float,
        buffer_preview: str,
        fps: float,
        in_comment: bool = False,
        confirming_eof: bool = False
    ):
        """Dibuja el banner HUD superior y la barra de información con diseño moderno."""
        h, w, _ = frame.shape
        hud_h = 84

        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (w, hud_h), (18, 22, 28), -1)
        cv2.rectangle(overlay, (0, h - 30), (w, h), (18, 22, 28), -1)
        cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)

        accent_color = (60, 100, 255) if confirming_eof else ((180, 140, 255) if in_comment else (60, 180, 240))
        cv2.line(frame, (0, hud_h), (w, hud_h), accent_color, 2, cv2.LINE_AA)

        title = "VAGO VISION DETECTOR"
        if in_comment:
            title += "  [COMENTARIO ACTIVO]"
        elif confirming_eof:
            title += "  [CONFIRMANDO FIN DE PROGRAMA]"
        cv2.putText(frame, title, (18, 26), self.font, 0.56, (255, 255, 255), 2, cv2.LINE_AA)
        cv2.putText(frame, f"FPS: {fps:.1f}", (w - 110, 26), self.font, 0.50, (140, 220, 160), 1, cv2.LINE_AA)

        inst_label = f"Instruccion: {instruction_str}"
        cv2.putText(frame, inst_label, (18, 54), self.font, 0.54, (80, 230, 255), 2, cv2.LINE_AA)

        gesture_text = f"Gesto: {active_gesture}"
        cv2.putText(frame, gesture_text, (w - 390, 54), self.font, 0.50, (255, 210, 80), 1, cv2.LINE_AA)

        bar_w = 80
        bar_x = w - 120
        bar_y = 44
        cv2.rectangle(frame, (bar_x, bar_y), (bar_x + bar_w, bar_y + 12), (50, 60, 70), -1)
        fill_w = int(bar_w * np.clip(debounce_progress, 0.0, 1.0))
        bar_fill_color = (80, 120, 255) if confirming_eof else (60, 240, 140)
        if fill_w > 0:
            cv2.rectangle(frame, (bar_x, bar_y), (bar_x + fill_w, bar_y + 12), bar_fill_color, -1)
        cv2.rectangle(frame, (bar_x, bar_y), (bar_x + bar_w, bar_y + 12), (180, 190, 200), 1)

        if buffer_preview:
            buf_tag = f"Buffer: [{buffer_preview}]"
            cv2.putText(frame, buf_tag, (18, 76), self.font, 0.40, (255, 140, 80), 1, cv2.LINE_AA)

        controls_text = (
            "[Q] Salir | [C] Limpiar | [M] Espejo | "
            "Bloques: Cuernos={ / Shaka=} | Fin: Doble Puno=[EOF]"
        )
        cv2.putText(frame, controls_text, (18, h - 10), self.font, 0.41, (180, 190, 200), 1, cv2.LINE_AA)


# =============================================================================
# BUCLE PRINCIPAL DE EJECUCIÓN Y MÁQUINA DE ESTADOS DE SESIÓN
# =============================================================================
def _build_event(
    token: str,
    right_hand: Optional[DetectedHand],
    left_hand: Optional[DetectedHand],
    hand_role: str,
    quadrant: Optional[Tuple[int, int]] = None,
    timestamp: Optional[float] = None
) -> TokenEvent:
    """Construye un TokenEvent con metadatos geométricos y de confianza (V04)."""
    pos: Optional[Tuple[float, float]] = None
    conf = 1.0
    if hand_role == "Left" and left_hand is not None:
        tip = left_hand.norm_landmarks[INDEX_TIP]
        pos = (float(tip[0]), float(tip[1]))
        conf = left_hand.confidence
    elif hand_role == "Right" and right_hand is not None:
        tip = right_hand.norm_landmarks[INDEX_TIP]
        pos = (float(tip[0]), float(tip[1]))
        conf = right_hand.confidence
        if token == "[INDEX_EXTENDED]" and quadrant is None:
            quadrant = QuadrantManager.point_to_quadrant(pos[0], pos[1])
    elif hand_role == "Both" and right_hand is not None and left_hand is not None:
        r_mid = right_hand.norm_landmarks[MIDDLE_MCP]
        l_mid = left_hand.norm_landmarks[MIDDLE_MCP]
        pos = (float((r_mid[0] + l_mid[0]) / 2.0), float((r_mid[1] + l_mid[1]) / 2.0))
        conf = min(right_hand.confidence, left_hand.confidence)

    return TokenEvent(
        token=token,
        timestamp=time.time() if timestamp is None else timestamp,
        hand=hand_role,
        confidence=conf,
        position=pos,
        quadrant=quadrant
    )


class VisionSession:
    """
    Máquina de estados por fotograma del módulo de visión.
    Encapsula el pipeline completo (buffer multidígito, clasificación bimanual/estática,
    trayectorias dinámicas, antirrebote, [DELIM_END], [EOF] y cuadrantes) para su uso
    tanto desde main() como desde pruebas automatizadas de integración.
    """
    def __init__(
        self,
        debounce_frames: int = 6,
        delim_end_frames: int = 10,
        eof_confirm_frames: int = 12,
        eof_token: str = "[EOF]",
        exit_on_eof: bool = False,
        multidigit_timeout_sec: float = 1.0,
        dynamic_cooldown_sec: float = 0.6,
        trajectory_len: int = 26,
        metadata_out: Optional[str] = None,
        truncate_metadata: bool = False,
        debounce_sec: Optional[float] = None,
        delim_end_sec: Optional[float] = None,
        eof_confirm_sec: Optional[float] = None,
        token_emitter: Optional[TokenStreamEmitter] = None,
    ):
        self.debounce_frames = max(1, debounce_frames)
        self.eof_confirm_frames = max(self.debounce_frames, eof_confirm_frames)
        self.eof_token = eof_token
        self.exit_on_eof = exit_on_eof
        self.debounce_sec = debounce_sec
        self.eof_confirm_sec = eof_confirm_sec

        self.quad_manager = QuadrantManager(debounce_frames=self.debounce_frames, require_pointing=True)
        self.classifier = GestureClassifier(
            trajectory_len=trajectory_len,
            delim_end_frames=delim_end_frames,
            dynamic_cooldown_sec=dynamic_cooldown_sec,
            eof_token=eof_token,
            delim_end_sec=delim_end_sec
        )
        self.multidigit_buffer = MultidigitBuffer(timeout_sec=multidigit_timeout_sec)
        self.token_emitter = (
            token_emitter
            if token_emitter is not None
            else TokenStreamEmitter(metadata_out=metadata_out, truncate_metadata=truncate_metadata)
        )

        self.candidate_gesture: str = "[REST_STATE]"
        self.candidate_since: Optional[float] = None
        self.gesture_counter: int = 0
        self.active_stable_gesture: str = "[REST_STATE]"
        self.last_emitted_token: str = ""
        self.should_exit: bool = False

    def flush_buffered_number(self, now: Optional[float] = None) -> Optional[str]:
        flushed_num = self.multidigit_buffer.flush()
        if flushed_num:
            ts = time.time() if now is None else now
            ev = TokenEvent(
                token=flushed_num,
                timestamp=ts,
                hand=self.multidigit_buffer.last_hand,
                confidence=self.multidigit_buffer.last_confidence,
                position=self.multidigit_buffer.last_position
            )
            self.token_emitter.emit_token(flushed_num, event=ev)
            return flushed_num
        return None

    def reset_instruction(self):
        """Limpia la instrucción actual, el buffer numérico y la selección de cuadrante."""
        self.token_emitter.current_instruction_tokens.clear()
        self.multidigit_buffer.digits.clear()
        self.multidigit_buffer.in_rest_window = False
        self.quad_manager.reset()
        self.classifier.clear_trajectory()

    def close(self):
        self.token_emitter.close()

    def step(
        self,
        detected_hands: List[DetectedHand],
        now: Optional[float] = None
    ) -> List[str]:
        """Procesa un fotograma de manos detectadas y retorna los tokens emitidos en este paso."""
        ts = time.time() if now is None else now
        emitted_tokens: List[str] = []

        left_hand: Optional[DetectedHand] = None
        right_hand: Optional[DetectedHand] = None
        for hand in detected_hands:
            if hand.label == "Left" and left_hand is None:
                left_hand = hand
            elif hand.label == "Right" and right_hand is None:
                right_hand = hand

        # -------------------------------------------------------------
        # 1. EVALUAR BUFFER MULTIDÍGITOS POR TIMEOUT (V03)
        # -------------------------------------------------------------
        flushed_num = self.multidigit_buffer.check_timeout(now=ts)
        if flushed_num:
            ev = TokenEvent(
                token=flushed_num,
                timestamp=ts,
                hand=self.multidigit_buffer.last_hand,
                confidence=self.multidigit_buffer.last_confidence,
                position=self.multidigit_buffer.last_position
            )
            self.token_emitter.emit_token(flushed_num, event=ev)
            emitted_tokens.append(flushed_num)

        # -------------------------------------------------------------
        # 2. CLASIFICAR POSTURA BIMANUAL / ESTÁTICA / CINEMÁTICA (V02)
        # -------------------------------------------------------------
        detected_gesture, detected_num = self.classifier.classify_static_and_kinematic(
            right_hand, left_hand, now=ts
        )
        suppress_quad = self.classifier.is_bimanual_active

        # -------------------------------------------------------------
        # 3. EVALUAR GESTOS DINÁMICOS DE TRAYECTORIA SOLO SI APLICA (V01/V03)
        # -------------------------------------------------------------
        allow_trajectory = (
            not self.classifier.is_bimanual_active
            and not self.multidigit_buffer.is_active()
            and detected_gesture not in ("[REST_STATE]", "[DELIM_END]", self.eof_token)
            and detected_num is None
        )
        dyn_token = self.classifier.update_trajectory_gestures(
            right_hand, allow_trajectory=allow_trajectory, now=ts
        )

        if dyn_token or detected_gesture == "[SIDE_SWIPE]":
            event_token = dyn_token if dyn_token else "[SIDE_SWIPE]"
            self.classifier.clear_trajectory()
            flushed = self.flush_buffered_number(now=ts)
            if flushed:
                emitted_tokens.append(flushed)
            ev = _build_event(event_token, right_hand, left_hand, "Right", timestamp=ts)
            self.token_emitter.emit_token(event_token, event=ev)
            emitted_tokens.append(event_token)
            self.candidate_gesture = event_token
            self.candidate_since = ts
            self.gesture_counter = self.debounce_frames
            self.active_stable_gesture = event_token
            self.last_emitted_token = event_token
            suppress_quad = False
        elif detected_gesture == "[DELIM_END]":
            # [DELIM_END] ya fue estabilizado por delim_end_frames (V03):
            # no debe pasar por un segundo debounce_frames.
            self.classifier.clear_trajectory()
            self.candidate_gesture = "[DELIM_END]"
            self.candidate_since = ts
            self.gesture_counter = self.debounce_frames
            self.active_stable_gesture = "[DELIM_END]"
            if self.token_emitter.has_pending_instruction() or self.multidigit_buffer.is_active():
                flushed = self.flush_buffered_number(now=ts)
                if flushed:
                    emitted_tokens.append(flushed)
                ev = _build_event("[DELIM_END]", right_hand, left_hand, "None", timestamp=ts)
                self.token_emitter.emit_token("[DELIM_END]", event=ev)
                emitted_tokens.append("[DELIM_END]")
                self.last_emitted_token = "[DELIM_END]"
                self.quad_manager.reset()
        else:
            # Si el usuario está trazando activamente con el índice (o recién terminó
            # un gesto de trayectoria dentro de su cooldown), no confirmar [INDEX_EXTENDED].
            in_trajectory_cooldown = (
                self.active_stable_gesture in ("[ZIG_ZAG_MOTION]", "[LOOP_CIRCULAR]")
                and (ts - self.classifier.last_dynamic_time) < self.classifier.dynamic_cooldown_sec
            )
            if detected_gesture == "[INDEX_EXTENDED]" and (
                self.classifier.is_tracing_motion() or in_trajectory_cooldown
            ):
                self.candidate_gesture = "[REST_STATE]"
                self.candidate_since = None
                self.gesture_counter = 0
            else:
                if detected_gesture == self.candidate_gesture:
                    self.gesture_counter += 1
                    if self.candidate_since is None:
                        self.candidate_since = ts
                else:
                    self.candidate_gesture = detected_gesture
                    self.candidate_since = ts
                    self.gesture_counter = 1

                is_eof_candidate = self.candidate_gesture == self.eof_token
                required_frames = (
                    self.eof_confirm_frames if is_eof_candidate else self.debounce_frames
                )
                required_sec = (
                    self.eof_confirm_sec if is_eof_candidate else self.debounce_sec
                )
                time_ready = (
                    required_sec is None
                    or (self.candidate_since is not None and (ts - self.candidate_since) >= required_sec)
                )

                if self.gesture_counter >= required_frames and time_ready:
                    if self.candidate_gesture != self.active_stable_gesture:
                        self.active_stable_gesture = self.candidate_gesture

                        if self.active_stable_gesture == "[REST_STATE]":
                            self.classifier.clear_trajectory()
                            self.multidigit_buffer.enter_rest(now=ts)
                            self.last_emitted_token = ""
                        elif self.active_stable_gesture == self.eof_token:
                            self.classifier.clear_trajectory()
                            flushed = self.flush_buffered_number(now=ts)
                            if flushed:
                                emitted_tokens.append(flushed)
                            ev = _build_event(self.eof_token, right_hand, left_hand, "Both", timestamp=ts)
                            self.token_emitter.emit_token(self.eof_token, event=ev)
                            emitted_tokens.append(self.eof_token)
                            self.last_emitted_token = self.eof_token
                            self.quad_manager.reset()
                            if self.exit_on_eof:
                                self.should_exit = True
                        elif detected_num is not None:
                            self.classifier.clear_trajectory()
                            hand_role = "Both" if self.classifier.is_bimanual_active else "Right"
                            ref_hand = right_hand if right_hand is not None else left_hand
                            pos = (
                                (float(ref_hand.norm_landmarks[INDEX_TIP, 0]),
                                 float(ref_hand.norm_landmarks[INDEX_TIP, 1]))
                                if ref_hand is not None else None
                            )
                            conf = ref_hand.confidence if ref_hand is not None else 1.0
                            self.multidigit_buffer.push_digit(
                                detected_num,
                                hand=hand_role,
                                confidence=conf,
                                position=pos,
                                now=ts
                            )
                            self.last_emitted_token = f"[NUM_{detected_num}]"
                        else:
                            self.classifier.clear_trajectory()
                            flushed = self.flush_buffered_number(now=ts)
                            if flushed:
                                emitted_tokens.append(flushed)
                            if self.active_stable_gesture == "[CROSS_ARMS]":
                                self.classifier.in_comment = True
                            elif self.active_stable_gesture == "[UNCROSS]":
                                self.classifier.in_comment = False

                            if self.active_stable_gesture != self.last_emitted_token:
                                hand_role = "Both" if self.classifier.is_bimanual_active else "Right"
                                ev = _build_event(
                                    self.active_stable_gesture,
                                    right_hand,
                                    left_hand,
                                    hand_role,
                                    timestamp=ts
                                )
                                self.token_emitter.emit_token(self.active_stable_gesture, event=ev)
                                emitted_tokens.append(self.active_stable_gesture)
                                self.last_emitted_token = self.active_stable_gesture

        # -------------------------------------------------------------
        # 4. ACTUALIZAR CUADRANTE ESPACIAL (Mano Izquierda, suprimible por V02)
        # -------------------------------------------------------------
        if not self.should_exit:
            new_quad_token = self.quad_manager.update(left_hand, suppress=suppress_quad)
            if new_quad_token:
                flushed = self.flush_buffered_number(now=ts)
                if flushed:
                    emitted_tokens.append(flushed)
                ev = _build_event(
                    new_quad_token,
                    right_hand,
                    left_hand,
                    "Left",
                    quadrant=self.quad_manager.active_grid_pos,
                    timestamp=ts
                )
                self.token_emitter.emit_token(new_quad_token, event=ev)
                emitted_tokens.append(new_quad_token)

        return emitted_tokens


def main():
    parser = argparse.ArgumentParser(description="VAGO - Detector de Gestos y Generador de Tokens en Tiempo Real")
    parser.add_argument("--camera", type=int, default=0, help="Índice de la cámara web (default: 0)")
    parser.add_argument("--video", type=str, default=None, help="Ruta a archivo de video para análisis offline")
    parser.add_argument("--width", type=int, default=1280, help="Ancho de captura de video (default: 1280)")
    parser.add_argument("--height", type=int, default=720, help="Alto de captura de video (default: 720)")
    parser.add_argument("--mirror", action="store_true", default=True, help="Activar modo espejo (default: True)")
    parser.add_argument("--no-mirror", dest="mirror", action="store_false", help="Desactivar modo espejo")
    parser.add_argument("--headless", action="store_true", default=False, help="Ejecutar sin ventana OpenCV")
    parser.add_argument("--debounce", type=int, default=6, help="Fotogramas mínimos de antirrebote (default: 6)")
    parser.add_argument(
        "--debounce-sec",
        type=float,
        default=None,
        help="Tiempo mínimo opcional en segundos de antirrebote para estabilizar entre FPS variables (V08)"
    )
    parser.add_argument(
        "--delim-end-frames",
        type=int,
        default=10,
        help="Fotogramas con manos bajas/ausentes para confirmar [DELIM_END] (default: 10)"
    )
    parser.add_argument(
        "--delim-end-sec",
        type=float,
        default=None,
        help="Tiempo mínimo opcional en segundos con manos bajas/ausentes para [DELIM_END] (V08)"
    )
    parser.add_argument(
        "--eof-confirm-frames",
        type=int,
        default=12,
        help="Fotogramas sosteniendo doble puño para confirmar fin de programa (default: 12)"
    )
    parser.add_argument(
        "--eof-confirm-sec",
        type=float,
        default=None,
        help="Tiempo mínimo opcional en segundos sosteniendo doble puño para [EOF] (V08)"
    )
    parser.add_argument(
        "--eof-token",
        type=str,
        choices=list(EOF_TOKENS),
        default="[EOF]",
        help="Token simbólico emitido al confirmar fin de programa (default: [EOF])"
    )
    parser.add_argument(
        "--exit-on-eof",
        action="store_true",
        default=False,
        help="Finalizar el proceso limpiamente tras emitir el token de fin de programa"
    )
    parser.add_argument(
        "--metadata-out",
        type=str,
        default=None,
        help="Ruta opcional para guardar metadatos JSONL (V04) sin afectar stdout"
    )
    parser.add_argument(
        "--metadata-truncate",
        action="store_true",
        default=False,
        help="Sobrescribir --metadata-out al iniciar la sesión para evitar mezclar ejecuciones previas"
    )
    args = parser.parse_args()

    video_source = args.video if args.video is not None else args.camera
    cap = cv2.VideoCapture(video_source)

    if not cap.isOpened():
        sys.stderr.write(f"[ERROR] No se pudo abrir la fuente de video: {video_source}\n")
        sys.stderr.flush()
        sys.exit(1)

    if args.video is None:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)

    tracker = HandTracker(max_hands=2, min_detection_conf=0.55, min_track_conf=0.55)
    session = VisionSession(
        debounce_frames=args.debounce,
        delim_end_frames=args.delim_end_frames,
        eof_confirm_frames=args.eof_confirm_frames,
        eof_token=args.eof_token,
        exit_on_eof=args.exit_on_eof,
        metadata_out=args.metadata_out,
        truncate_metadata=args.metadata_truncate,
        debounce_sec=args.debounce_sec,
        delim_end_sec=args.delim_end_sec,
        eof_confirm_sec=args.eof_confirm_sec,
    )
    visualizer = ModernVisualizer()
    is_mirrored = args.mirror

    window_name = "VAGO - Modulo de Vision en Tiempo Real"
    if not args.headless:
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(window_name, args.width, args.height)

    try:
        while cap.isOpened():
            ret, frame = cap.read()
            if not ret or frame is None:
                if args.video is not None:
                    break
                continue

            if is_mirrored:
                frame = cv2.flip(frame, 1)

            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            detected_hands = tracker.process(rgb_frame, is_mirrored=is_mirrored)

            session.step(detected_hands)
            if session.should_exit:
                break

            # -------------------------------------------------------------
            # 5. RENDERIZADO VISUAL EN LA VENTANA DE OPENCV
            # -------------------------------------------------------------
            if not args.headless:
                fps = visualizer.update_fps()
                confirming_eof = (
                    session.candidate_gesture == args.eof_token
                    and session.active_stable_gesture != args.eof_token
                )
                denom = float(session.eof_confirm_frames if confirming_eof else session.debounce_frames)
                progress = min(1.0, session.gesture_counter / denom)

                visualizer.draw_quadrants(frame, session.quad_manager, session.quad_manager.active_grid_pos)
                visualizer.draw_motion_trail(frame, session.classifier.trajectory)
                visualizer.draw_hand_skeleton(frame, detected_hands)
                visualizer.draw_hud(
                    frame=frame,
                    instruction_str=session.token_emitter.get_current_instruction_str(),
                    active_gesture=session.active_stable_gesture,
                    debounce_progress=progress,
                    buffer_preview=session.multidigit_buffer.get_preview(),
                    fps=fps,
                    in_comment=session.classifier.in_comment,
                    confirming_eof=confirming_eof
                )

                cv2.imshow(window_name, frame)

                key = cv2.waitKey(1) & 0xFF
                if key == ord('q') or key == 27:
                    break
                elif key == ord('c') or key == ord('C'):
                    session.reset_instruction()
                elif key == ord('m') or key == ord('M'):
                    is_mirrored = not is_mirrored

    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        tracker.close()
        session.close()
        if not args.headless:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
