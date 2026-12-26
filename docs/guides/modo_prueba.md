# VAGO — Guía de Prueba en Vivo con Cámara y Verificación

Esta guía permite probar en una sola sesión real frente a la webcam todos los cambios del registro de diseño ([PDF](../design/VAGO_registro_diseno_actualizado.pdf)) y las nuevas señas del sistema:

- Cuadrantes en mano izquierda vs. acciones en mano derecha (**V02 / V05**).
- Multidígitos usando puño individual como reposo neutro (**V03**).
- Nuevas señas de bloques/corchetes: **`[BLOCK_START]` (🤘 / 🤟)** y **`[BLOCK_END]` (🤙)**.
- Desambiguación **`[ARMS_CROSSED_IF]`** vs. **`[CROSS_ARMS]` / `[UNCROSS]`** (**V07**).
- Nueva seña deliberada de fin de programa: **`[EOF]` (doble puño cerrado)** (**L07 / V03**).
- Exportación de metadatos espaciales sin afectar `stdout` (**V04 / V06**).

---

## 0. Ejecución desde la raíz del repositorio con Docker Compose

El proyecto incluye `docker-compose.yml`, `docker/compiler/Dockerfile` (compila automáticamente DeSiGNAR y `vago_lexer` en C++17) y `docker/detector/Dockerfile` (Python 3.11 + OpenCV + MediaPipe).

### A. Levantar el pipeline completo en vivo (`detector` + `lexer`)
En Linux con entorno gráfico X11, habilita el acceso de Docker a tu pantalla y levanta ambos servicios:

```bash
xhost +local:docker
docker compose up --build
```

¿Qué ocurre automáticamente al ejecutar `docker compose up`?
1. El contenedor `vago-lexer` ejecuta las **33 pruebas unitarias C++** al arrancar y queda escuchando en tiempo real el archivo compartido `shared/session.vago`.
2. El contenedor `vago-detector` abre la ventana de la cámara (`/dev/video0`), escribe cada instrucción completada en `shared/session.vago` y guarda los metadatos V04 en `shared/metadata.jsonl`.
3. Cada vez que cierras una instrucción con `[DELIM_END]` o el programa con `[EOF]`, `vago-lexer` la tokeniza automáticamente y muestra los tokens en la consola de Compose.

**Opciones útiles mediante variables de entorno:**
```bash
# Usar otra cámara (/dev/video2) y cerrar automáticamente al detectar [EOF]:
CAMERA_DEVICE=/dev/video2 VAGO_EXIT_ON_EOF=1 docker compose up

# Emitir [REST_STATE_FINAL] en lugar de [EOF]:
VAGO_EOF_TOKEN="[REST_STATE_FINAL]" docker compose up

# Modo sin ventana gráfica (headless):
VAGO_HEADLESS=1 docker compose up
```

### B. Ejecutar solo las pruebas automatizadas en Docker (sin cámara ni X11)
```bash
docker compose --profile test run --rm --build lexer-test
docker compose --profile test run --rm --build detector-test
```

### C. Analizar un archivo de ejemplo con el lexer en Docker
```bash
docker compose run --rm lexer /app/examples/full_example3.vago
```

> Al terminar con la interfaz gráfica en Linux, puedes revocar el permiso X11 con `xhost -local:docker`.

---

## 1. Requisitos y ejecución local (sin Docker)

Instala las dependencias del módulo de visión:

```bash
pip install -r detector/requirements.txt
```

Ejecuta el detector guardando los tokens en `/tmp/prueba_camara.vago` y los metadatos en `/tmp/vago_meta.jsonl` (viendo los tokens en consola en tiempo real):

```bash
python3 detector/src/vision_detector.py \
  --exit-on-eof \
  --metadata-out /tmp/vago_meta.jsonl | tee /tmp/prueba_camara.vago
```

> **Atajos en la ventana:** `M` alterna modo espejo, `C` limpia la línea actual, `Q` o `ESC` cierra manualmente.

---

## 2. Guion de prueba paso a paso frente a la cámara

### Bloque A — Línea con número multidígito (`[NUM_45]`) y fin de instrucción (`[DELIM_END]`)

| Paso | Mano | Gesto físico frente a la cámara | Token esperado |
| :--- | :--- | :--- | :--- |
| 1 | Izquierda | Apunta con el **índice** al cuadrante superior-izquierdo | `[ID_QUAD_1]` |
| 2 | Derecha | Mueve el índice haciendo **zig-zag horizontal** rápido | `[ZIG_ZAG_MOTION]` |
| 3 | Izquierda | Apunta con el **índice** al cuadrante superior-centro | `[ID_QUAD_2]` |
| 4 | Derecha | Muestra **4 dedos** → cierra en **puño individual** (< 1 s, `[REST_STATE]`) → muestra **5 dedos** → espera 1 s | `[NUM_45]` |
| 5 | Ambas | **Baja o retira ambas manos** del encuadre ~0.5 s | `[DELIM_END]` |

**Línea esperada en consola:**
```text
[ID_QUAD_1] [ZIG_ZAG_MOTION] [ID_QUAD_2] [NUM_45] [DELIM_END]
```

---

### Bloque B — Condicional (`if`), nuevas señas de bloque (`{` `}`) y comentario

| Paso | Mano | Gesto físico frente a la cámara | Token esperado |
| :--- | :--- | :--- | :--- |
| 1 | Ambas | **Cruza ambos índices en X** (solo índice extendido en cada mano) | `[ARMS_CROSSED_IF]` |
| 2 | Derecha | **Cuernos / Rock (🤘 o 🤟):** índice + meñique extendidos, medio y anular cerrados | `[BLOCK_START]` |
| 3 | Ambas | **Superpón ambas palmas abiertas** (4–5 dedos); el HUD mostrará `[COMENTARIO ACTIVO]` | `[CROSS_ARMS]` |
| 4 | Izquierda | Apunta al cuadrante superior-derecho (token dentro del comentario) | `[ID_QUAD_3]` |
| 5 | Ambas | **Separa ampliamente ambas palmas abiertas** para cerrar el comentario | `[UNCROSS]` |
| 6 | Izquierda | Apunta con el índice al cuadrante superior-izquierdo | `[ID_QUAD_1]` |
| 7 | Derecha | **Palma plana horizontal hacia arriba** | `[PALM_UP]` |
| 8 | Derecha | Muestra **5 dedos abiertos** mirando a cámara y espera 1 s | `[NUM_5]` |
| 9 | Derecha | **Shaka (🤙):** pulgar + meñique extendidos, los 3 dedos centrales cerrados | `[BLOCK_END]` |
| 10 | Ambas | **Baja o retira ambas manos** ~0.5 s | `[DELIM_END]` |

**Línea esperada en consola:**
```text
[ARMS_CROSSED_IF] [BLOCK_START] [CROSS_ARMS] [ID_QUAD_3] [UNCROSS] [ID_QUAD_1] [PALM_UP] [NUM_5] [BLOCK_END] [DELIM_END]
```

---

### Bloque C — Fin deliberado de programa (`[EOF]`)

| Paso | Mano | Gesto físico frente a la cámara | Token esperado |
| :--- | :--- | :--- | :--- |
| 1 | Ambas | Levanta **ambas manos en puño cerrado** y sostén hasta llenar la barra azul (`[CONFIRMANDO FIN DE PROGRAMA]`) | `[EOF]` |

Con `--exit-on-eof`, el detector emitirá `[EOF]` y cerrará la cámara automáticamente.

> Si prefieres emitir `[REST_STATE_FINAL]` en lugar de `[EOF]`, agrega `--eof-token "[REST_STATE_FINAL]"`.

---

## 3. Verificación de resultados e integración con el lexer

1. **Revisar los tokens capturados:**
   ```bash
   cat /tmp/prueba_camara.vago
   ```
2. **Revisar los metadatos espaciales (V04):**
   ```bash
   cat /tmp/vago_meta.jsonl
   ```
   Cada línea JSON contiene `token`, `timestamp`, `hand`, `confidence`, `position` y `quadrant`.
3. **Validar la salida con el analizador léxico en C++ (V06):**
   ```bash
   # Linux (GCC)
   ./build/gcc/Release/vago_lexer /tmp/prueba_camara.vago

   # Windows (MSVC)
   .\build\cl\Release\vago_lexer.exe prueba_camara.vago
   ```
   El lexer debe tokenizar todo sin errores y descartar automáticamente el comentario `[CROSS_ARMS] [ID_QUAD_3] [UNCROSS]`.

---

## 4. Pruebas automatizadas (sin cámara)

### Detector Python
```bash
python3 -m detector.tests.test_detector
```

### Analizador léxico C++ (33 casos CTest)
Requiere CMake >= 3.28 y DeSiGNAR 4.0.0 instalados:

```bash
# Linux (GCC/C++17)
cmake --preset gcc -DCMAKE_PREFIX_PATH="/ruta/a/installed_designar"
cmake --build --preset gcc-release
ctest --preset gcc-release
```

```cmd
:: Windows (MSVC x64, desde la raíz)
cmake --preset cl -DCMAKE_PREFIX_PATH="C:/ruta/a/installed_designar"
cmake --build --preset cl-release
ctest --preset cl-release
```
