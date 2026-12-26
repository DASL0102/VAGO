# Detector de gestos de VAGO

El detector procesa imágenes de una cámara o de un video y escribe las etiquetas de gestos en la salida estándar. El modelo de MediaPipe se encuentra en `detector/models/hand_landmarker.task`. La opción `--metadata-out` permite guardar las coordenadas, el tiempo y la confianza por separado.

Ejecuta los comandos desde la raíz de VAGO.

## Pruebas sin cámara

```sh
docker compose --profile test run --build --rm detector-test
```

## Ejecución local

En un entorno virtual de Python con las dependencias de visión, ejecuta el módulo de pruebas desde la raíz para que Python localice `detector.src`.

```sh
python -m pip install -r detector/requirements.txt
python -m detector.tests.test_detector
python detector/src/vision_detector.py --help
```

Consulta la [guía de visión](../docs/guides/vision.md) para configurar el detector y la [prueba en vivo](../docs/guides/modo_prueba.md) para verificar la integración con el lexer.
