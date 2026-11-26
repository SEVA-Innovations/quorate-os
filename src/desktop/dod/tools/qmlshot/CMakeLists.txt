# qmlshot: offscreen renderer for Quorate QML previews (development tool, not packaged).
cmake_minimum_required(VERSION 3.20)
project(qmlshot LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_AUTOMOC ON)
find_package(Qt6 6.5 REQUIRED COMPONENTS Gui Qml Quick)
add_executable(qmlshot main.cpp)
target_link_libraries(qmlshot PRIVATE Qt6::Gui Qt6::Qml Qt6::Quick)
