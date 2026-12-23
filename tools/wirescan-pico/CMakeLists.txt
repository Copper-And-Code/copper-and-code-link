# SPDX-License-Identifier: MIT
# The Pico W's side of tools/wirescan.py: reads and drives its GPIOs on command, from USB.
#   scripts/setup-deps.sh && cmake -S tools/wirescan-pico -B tools/wirescan-pico/build -G Ninja \
#       && ninja -C tools/wirescan-pico/build
cmake_minimum_required(VERSION 3.13)
set(PICO_BOARD pico_w CACHE STRING "Target board")
set(PICO_SDK_PATH ${CMAKE_CURRENT_LIST_DIR}/../../third_party/pico-sdk CACHE PATH "pico-sdk")
include(${PICO_SDK_PATH}/external/pico_sdk_import.cmake)
project(wirescan C CXX ASM)
pico_sdk_init()
add_executable(wirescan main.c)
target_link_libraries(wirescan pico_stdlib)
pico_enable_stdio_usb(wirescan 1)
pico_enable_stdio_uart(wirescan 0)
pico_add_extra_outputs(wirescan)
