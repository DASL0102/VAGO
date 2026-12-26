find_package(Designar CONFIG REQUIRED)

add_subdirectory(lexer)
if(VAGO_BUILD_CLI)
    add_subdirectory(cli)
endif()
