# VAGO

**Visual Actions to Geometric Output** es un proyecto de la materia Compiladores. El detector identifica gestos con MediaPipe y emite etiquetas como `[ID_QUAD_1]`. El analizador léxico de C++17 usa DeSiGNAR para clasificar esas etiquetas y conservar sus posiciones.

Esta versión permite probar el detector y el lexer por separado o conectarlos mediante un archivo. El análisis sintáctico, la validación semántica y la generación de QML quedan para entregas posteriores.

## Desarrollo con VS Code

Abre la raíz de VAGO en VS Code con Docker en ejecución y la extensión **Dev Containers** instalada. Ejecuta **Dev Containers: Reopen in Container** desde la paleta de comandos. Al crear el entorno se configura CMake y se compila el lexer en Debug.

Para comprobar DeSiGNAR, Qt Quick, el modelo de MediaPipe y las pruebas de ambos módulos, ejecuta en la terminal del contenedor:

```sh
bash docker/development/verify.sh
```

La [guía del entorno de desarrollo](docs/guides/desarrollo.md) explica los requisitos, los presets de CMake, el modo sin pantalla y cómo actualizar las dependencias.

## Primera prueba con Docker

Desde la raíz del repositorio, con Docker y Compose en ejecución, se pueden probar ambos módulos sin cámara ni pantalla.

```sh
docker compose --profile test run --build --rm lexer-test
docker compose --profile test run --build --rm detector-test
docker compose --profile test run --rm lexer-test /app/examples/line.vago
```

El último comando debe producir cinco tokens en orden, `TK_ID`, `TK_KW_LINE`, `TK_ID`, `TK_NUM` y `TK_DELIM`. La [guía de prueba en vivo](docs/guides/modo_prueba.md) describe la configuración de cámara para Linux con X11. El servicio interactivo presupone acceso a `/dev/video0` y a la pantalla del anfitrión.

## Compilación local con CMake

Se requieren CMake 3.28 o posterior, Ninja, un compilador C++17 y una instalación de DeSiGNAR compatible. Ejecuta los comandos desde la raíz. Sustituye la ruta de ejemplo por el prefijo de instalación de la biblioteca.

### Windows con MSVC x64

Abre Developer PowerShell para Visual Studio con el entorno x64.

```powershell
cmake --preset cl -DCMAKE_PREFIX_PATH="C:/ruta/a/installed_designar"
cmake --build --preset cl-release
ctest --preset cl-release
.\build\cl\Release\vago_lexer.exe examples\line.vago
```

### Linux con GCC

```sh
cmake --preset gcc -DCMAKE_PREFIX_PATH="/ruta/a/installed_designar"
cmake --build --preset gcc-release
ctest --preset gcc-release
./build/gcc/Release/vago_lexer examples/line.vago
```

### Configuraciones compartidas

[Los presets](CMakePresets.json) usan Ninja Multi-Config. Cada entorno tiene su propio directorio de compilación. Las rutas personales se pueden guardar en `CMakeUserPresets.json`, excluido de Git y del contexto de Docker.

| Entorno | Configurar | Compilar y probar |
| --- | --- | --- |
| Windows | `cl` | `cl-debug`, `cl-release` |
| Linux | `gcc` | `gcc-debug`, `gcc-release` |
| Contenedor Linux | `docker` | `docker-debug`, `docker-release` |

En MSVC, verifica que DeSiGNAR y VAGO usen runtimes compatibles antes de elegir Debug. Las opciones `-DVAGO_BUILD_CLI=OFF` y `-DBUILD_TESTING=OFF` permiten omitir el ejecutable y las pruebas respectivamente.

## Directorios

| Ruta | Contenido |
| --- | --- |
| [compiler/lexer](compiler/lexer/README.md) | Biblioteca `vago_lexer_core`, reglas léxicas y pruebas CTest |
| [compiler/cli](compiler/cli/main.cpp) | Ejecutable `vago_lexer` que lee archivos `.vago` |
| [detector](detector/README.md) | Detector Python, modelo de manos y pruebas |
| [examples](examples/) | Programas de entrada para el compilador |
| [docker](docker/) | Imágenes y scripts de inicio de los servicios |
| [docs](docs/) | [Registro de diseño](docs/design/VAGO_registro_diseno_actualizado.pdf), [especificación de visión](docs/specifications/vision.md) y [guías](docs/guides/) |
