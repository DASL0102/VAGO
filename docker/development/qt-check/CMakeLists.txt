cmake_minimum_required(VERSION 3.28)
project(VagoQtCheck LANGUAGES CXX)

find_package(Qt6 REQUIRED COMPONENTS Quick QuickControls2 Multimedia)
add_executable(qt-check main.cpp)
target_compile_features(qt-check PRIVATE cxx_std_17)
target_link_libraries(qt-check PRIVATE Qt6::Quick Qt6::QuickControls2 Qt6::Multimedia)
