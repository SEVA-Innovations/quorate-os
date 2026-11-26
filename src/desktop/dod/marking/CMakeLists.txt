# quorate-marking: the classification banner (Qt 6 + LayerShellQt + kde_lockscreen_overlay_v1).
cmake_minimum_required(VERSION 3.20)
project(quorate-marking LANGUAGES C CXX)   # C: the wayland-scanner protocol code

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)

option(QUORATE_MARKING_WAYLAND "Build the Wayland (layer-shell + lock screen overlay) integration" ON)

find_package(Qt6 6.5 REQUIRED COMPONENTS Core Gui Qml Quick)

add_executable(quorate-marking main.cpp marking.qrc)
target_link_libraries(quorate-marking PRIVATE Qt6::Core Qt6::Gui Qt6::Qml Qt6::Quick)

if(QUORATE_MARKING_WAYLAND)
    find_package(Qt6 REQUIRED COMPONENTS WaylandClient GuiPrivate)
    find_package(LayerShellQt REQUIRED)
    find_package(PlasmaWaylandProtocols REQUIRED)
    qt6_generate_wayland_protocol_client_sources(quorate-marking
        FILES ${PLASMA_WAYLAND_PROTOCOLS_DIR}/kde-lockscreen-overlay-v1.xml)
    target_compile_definitions(quorate-marking PRIVATE QUORATE_WAYLAND)
    target_link_libraries(quorate-marking PRIVATE Qt6::WaylandClient Qt6::GuiPrivate LayerShellQt::Interface)
endif()

install(TARGETS quorate-marking RUNTIME DESTINATION libexec/quorate)
