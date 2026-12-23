# SPDX-License-Identifier: MIT
# Copper and Code Link companion firmware for the Pico W (RP2040 + CYW43439).
# Third-party sources in ../third_party, fetched at pinned revisions by scripts/setup-deps.sh:
# pico-sdk 2.3.0 (with its BTstack, cyw43-driver, lwIP, TinyUSB, mbedTLS) and Bluepad32.
#   scripts/setup-deps.sh && cmake -S companion -B companion/build -G Ninja && ninja -C companion/build
cmake_minimum_required(VERSION 3.13)
set(PICO_BOARD pico_w CACHE STRING "Target board")
set(THIRD_PARTY ${CMAKE_CURRENT_LIST_DIR}/../third_party)
set(PICO_SDK_PATH ${THIRD_PARTY}/pico-sdk CACHE PATH "pico-sdk")
if(NOT EXISTS ${PICO_SDK_PATH}/pico_sdk_init.cmake)
    message(FATAL_ERROR "no pico-sdk in ${PICO_SDK_PATH}: run scripts/setup-deps.sh")
endif()
include(${PICO_SDK_PATH}/external/pico_sdk_import.cmake)
project(cclink_companion C CXX ASM)
set(CMAKE_C_STANDARD 11)
pico_sdk_init()

# Bluetooth input (phase N3): Bluepad32 (with the keyboard PIN patch) and the SDK's BTstack;
# bt/btstack_config.h and bt/sdkconfig.h come from Bluepad32's Pico W example, src/repl_input.c
# from bt-usb-gamepad-bridge (same author, MIT). Bluepad32's own CMake links
# pico_cyw43_arch_none; here the same sources are built against the lwIP background arch, so
# that WiFi and Bluetooth share the CYW43.
set(BP32 ${THIRD_PARTY}/bluepad32/src/components/bluepad32)
file(GLOB BP32_SRCS ${BP32}/bt/*.c ${BP32}/controller/*.c ${BP32}/parser/*.c
    ${BP32}/platform/uni_platform.c ${BP32}/uni_*.c
    ${BP32}/arch/uni_console_pico.c ${BP32}/arch/uni_system_pico.c ${BP32}/arch/uni_log_pico.c
    ${BP32}/arch/uni_property_btstack_tlv.c)
list(FILTER BP32_SRCS EXCLUDE REGEX "uni_gpio\\.c$|uni_mouse_quadrature\\.c$")
add_library(bluepad32_cclink STATIC ${BP32_SRCS})
target_include_directories(bluepad32_cclink PUBLIC ${BP32}/include ${CMAKE_CURRENT_LIST_DIR}/bt ${CMAKE_CURRENT_LIST_DIR})
target_link_libraries(bluepad32_cclink PUBLIC pico_stdlib pico_cyw43_arch_lwip_threadsafe_background
    pico_btstack_ble pico_btstack_classic pico_btstack_cyw43
    pico_mbedtls_headers)  # lwipopts.h turns altcp TLS on for the lwIP sources built here too

add_executable(cclink src/main.c src/link.c src/proto.c src/net.c src/store.c src/bt.c
    src/repl_input.c src/tls.c src/roots_builtin.c)
target_include_directories(cclink PRIVATE ${CMAKE_CURRENT_LIST_DIR} ${CMAKE_CURRENT_LIST_DIR}/src)
target_compile_options(cclink PRIVATE -Wall -Wextra -Wno-unused-parameter)
# No build date in the image: the same sources give the same uf2
target_compile_definitions(cclink PRIVATE PICO_NO_BI_PROGRAM_BUILD_DATE=1)
# Bench only: cmake -DCCLINK_KEY_DIAG=ON logs every key and the text it gives, passwords included
option(CCLINK_KEY_DIAG "Log what is typed on the keyboard, in clear (bench)" OFF)
if(CCLINK_KEY_DIAG)
    target_compile_definitions(cclink PRIVATE CCLINK_KEY_DIAG=1)
endif()
# Bench only: cmake -DCCLINK_TLS_DIAG=ON logs a TLS stream that stops (tls_diag in src/net.c)
option(CCLINK_TLS_DIAG "Log a TLS stream that gives the host nothing (bench)" OFF)
if(CCLINK_TLS_DIAG)
    target_compile_definitions(cclink PRIVATE CCLINK_TLS_DIAG=1)
endif()
target_link_libraries(cclink PRIVATE pico_stdlib pico_cyw43_arch_lwip_threadsafe_background
    pico_flash hardware_flash pico_lwip_mdns pico_lwip_sntp pico_lwip_mbedtls pico_mbedtls
    bluepad32_cclink)
# USB CDC: a copy of the debug log and the 1200-baud reset into BOOTSEL (no input is read)
pico_enable_stdio_usb(cclink 1)
pico_enable_stdio_uart(cclink 0)
pico_add_extra_outputs(cclink)
