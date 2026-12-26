# Entorno de desarrollo de VAGO

## Primer inicio

1. En Windows, inicia Docker Desktop con contenedores Linux. En Linux, inicia Docker Engine y comprueba que tu usuario pueda usarlo.
2. Instala VS Code y la extensión [Dev Containers](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers). Abre la carpeta raíz de VAGO, donde está `CMakePresets.json`.
3. Ejecuta **Dev Containers: Reopen in Container** con `Ctrl+Shift+P`. La primera compilación descarga las dependencias y compila DeSiGNAR. Las siguientes reutilizan las capas de Docker.
4. Espera a que termine `postCreateCommand`. Abre una terminal integrada y ejecuta `bash docker/development/verify.sh`.

El proyecto se monta en `/workspaces/VAGO`. Los cambios en el código se guardan en el repositorio del anfitrión. El usuario del contenedor es `ubuntu`. La imagen de desarrollo registra únicamente `/workspaces/VAGO` como directorio de confianza de Git para admitir los permisos del montaje de Docker Desktop. Esta configuración queda dentro de la imagen. VS Code instala las extensiones de C++, CMake Tools, Python y el depurador de Python dentro del entorno.

## Trabajo diario

El preset `docker` utiliza GCC, C++17 y Ninja Multi-Config. Guarda los artefactos en `build/docker/`, separados de los de MSVC y de GCC nativo. Desde la raíz del proyecto en el contenedor:

```sh
cmake --build --preset docker-debug
ctest --preset docker-debug
./build/docker/Debug/vago_lexer examples/line.vago
python -m detector.tests.test_detector
```

Para compilar con optimizaciones, usa `cmake --build --preset docker-release` y `ctest --preset docker-release`. Al cambiar opciones de configuración vuelve a ejecutar `cmake --preset docker`. En CMake Tools, selecciona `docker` como preset de configuración. Para depurar el ejecutable con GDB:

```sh
gdb --args ./build/docker/Debug/vago_lexer examples/line.vago
```

Python 3.11 se ejecuta desde `/opt/vago-venv/bin/python`. El entorno usa [las dependencias del detector](../../detector/requirements.txt). Si VS Code recuerda un intérprete de otra instalación, ejecuta **Python: Select Interpreter** y selecciona esa ruta.

## Verificación sin periféricos

El [script de verificación](../../docker/development/verify.sh) compila el proyecto, ejecuta CTest y analiza un archivo de ejemplo. Después compila una prueba independiente de Qt 6 que carga QML con Qt Quick Controls, Shapes, Layouts y Multimedia en modo `offscreen`. Por último, carga el modelo local de MediaPipe, procesa un fotograma sintético y ejecuta las pruebas de Python.

El entorno de desarrollo funciona sin acceso a la cámara, al servidor gráfico o al socket de Docker. La prueba de Qt usa el modo sin pantalla solo durante su ejecución. Para el flujo en vivo de Linux con X11, consulta la [guía de cámara](modo_prueba.md).

## Cuándo reconstruir

- Al editar código, vuelve a compilar o ejecuta las pruebas directamente.
- Al cambiar el Dockerfile, las dependencias Python o la configuración del contenedor, ejecuta **Dev Containers: Rebuild Container**.
- Para salir, ejecuta **Dev Containers: Reopen Folder Locally**.

La [configuración de VS Code](../../.devcontainer/devcontainer.json) selecciona la etapa `development` del [Dockerfile de C++](../../docker/compiler/Dockerfile). Comparte con la imagen del lexer las herramientas de compilación y la revisión de DeSiGNAR 4.0.1. La etapa `runtime` sigue siendo la imagen ligera del lexer. El servicio de visión conserva su propia imagen.

## Uso opcional sin VS Code

Desde la raíz del repositorio en Bash o PowerShell, con Docker en ejecución:

```sh
docker build --target development -f docker/compiler/Dockerfile -t vago-dev:local .
docker run --rm -it --mount "type=bind,source=${PWD},target=/workspaces/VAGO" vago-dev:local bash
```

En Linux, si tu usuario tiene un UID distinto de 1000, utiliza Dev Containers para ajustar automáticamente los permisos del usuario del contenedor. En el modo manual, configura el proyecto una vez con `cmake --preset docker` o ejecuta el script de verificación.
