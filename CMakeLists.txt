cmake_minimum_required(VERSION 3.28)
project(VAGO LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}")

option(VAGO_BUILD_CLI "Build the VAGO command-line lexer" ON)
include(CTest)
add_subdirectory(compiler)
