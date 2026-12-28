cmake_minimum_required(VERSION 3.24)
project(VerySlot2Portable LANGUAGES C CXX)

# build.py supplies a private snapshot: module install rules and generators
# may write to both the source and build trees.
if(NOT VERYSLOT2_ROOT OR NOT IS_DIRECTORY "${VERYSLOT2_ROOT}/veryslot2_appdesktop")
    message(FATAL_ERROR "Run portable/build.py to prepare the module sources")
endif()
# Existing subprojects declare cmake_minimum_required(VERSION 3.5).
if(CMAKE_VERSION VERSION_GREATER_EQUAL 4)
    set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
endif()
set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTOUIC ON)
set(CMAKE_AUTORCC ON)
set(CMAKE_INCLUDE_CURRENT_DIR ON)
set(CMAKE_INSTALL_RPATH "$ORIGIN")
set(CMAKE_BUILD_WITH_INSTALL_RPATH ON)
set(HAVE_PARENT ON)
set(VERYSLOT2_TEST OFF)
set(LANGUAGES en ru)
set(UPDATE_LANG ON)
# Modules attach lupdate here. Build their .qm targets only, never update .ts.
add_custom_target(translations)
find_package(Qt5 5.15 REQUIRED COMPONENTS Core Widgets Gui Network LinguistTools)
# Older Qt 5.15 headers assume <limits> is transitively included by libstdc++.
if(Qt5Core_VERSION VERSION_LESS 5.15.3 AND CMAKE_CXX_COMPILER_VERSION VERSION_GREATER_EQUAL 11)
    add_compile_options("$<$<COMPILE_LANGUAGE:CXX>:-includelimits>")
endif()

include("${CMAKE_CURRENT_LIST_DIR}/../cmake/conan_provider.cmake")
detect_host_profile("${CMAKE_BINARY_DIR}/conan_host_profile")
foreach(module IN LISTS VERYSLOT2_MODULES)
    set(src "${VERYSLOT2_ROOT}/${module}")
    if(EXISTS "${src}/conanfile.py" OR EXISTS "${src}/conanfile.txt")
        set(out "${CMAKE_BINARY_DIR}/conan/${module}")
        execute_process(
            COMMAND conan install "${src}" --build=missing --output-folder "${out}"
                    -pr:h "${CMAKE_BINARY_DIR}/conan_host_profile"
                    -pr:b "${CMAKE_BINARY_DIR}/conan_host_profile"
                    --format=json
            OUTPUT_FILE "${CMAKE_BINARY_DIR}/${module}.graph.json"
            COMMAND_ERROR_IS_FATAL ANY)
        file(READ "${CMAKE_BINARY_DIR}/${module}.graph.json" graph)
        string(JSON generators GET "${graph}" graph nodes 0 generators_folder)
        cmake_path(CONVERT "${generators}" TO_CMAKE_PATH_LIST generators)
        list(PREPEND CMAKE_PREFIX_PATH "${generators}")
    endif()
endforeach()

foreach(module IN LISTS VERYSLOT2_MODULES)
    if(module STREQUAL "veryslot2_appdesktop")
        # Its default install assumes an SDK layout and copies every QPA plugin.
        # Keep the application target, select the platform via qmake in build.py.
        # The desktop embeds the configure time in every compilation command.
        # A plugin-only reconfigure must not invalidate those objects.
        if(NOT DEFINED ENV{SOURCE_DATE_EPOCH})
            file(TIMESTAMP "${VERYSLOT2_ROOT}/.desktop-updated" desktop_epoch "%s" UTC)
            set(ENV{SOURCE_DATE_EPOCH} "${desktop_epoch}")
        endif()
        add_subdirectory("${VERYSLOT2_ROOT}/${module}" "${module}" EXCLUDE_FROM_ALL)
        if(DEFINED desktop_epoch)
            unset(ENV{SOURCE_DATE_EPOCH})
            unset(desktop_epoch)
        endif()
        # Only the About dialog consumes BUILD_DATE. Keep other translation
        # units incremental when one desktop source changes.
        set(desktop_src "${VERYSLOT2_ROOT}/${module}/src")
        get_directory_property(desktop_defs DIRECTORY "${desktop_src}" COMPILE_DEFINITIONS)
        foreach(def IN LISTS desktop_defs)
            if(def MATCHES "^BUILD_DATE=")
                list(REMOVE_ITEM desktop_defs "${def}")
                set_property(SOURCE "${desktop_src}/aboutdialog.cpp" DIRECTORY "${desktop_src}"
                             APPEND PROPERTY COMPILE_DEFINITIONS "${def}")
            endif()
        endforeach()
        set_property(DIRECTORY "${desktop_src}" PROPERTY COMPILE_DEFINITIONS "${desktop_defs}")
        add_custom_target(portable_app ALL DEPENDS VerySlot2)
        install(TARGETS VerySlot2 RUNTIME DESTINATION .)
        get_directory_property(app_qm DIRECTORY "${VERYSLOT2_ROOT}/${module}/src" DEFINITION QM_FILES)
        install(FILES ${app_qm} DESTINATION plugins/app)
        # Module file(COPY) runs only at configure time. Refill every clean install.
        foreach(asset IN ITEMS help theme templates)
            install(DIRECTORY "${VERYSLOT2_ROOT}/${module}/src/${asset}" DESTINATION .)
        endforeach()
    else()
        add_subdirectory("${VERYSLOT2_ROOT}/${module}" "${module}")
        if(module STREQUAL "veryslot2_ctrlconst")
            install(DIRECTORY "${VERYSLOT2_ROOT}/${module}/TCL" DESTINATION plugins/ctrlconst)
        endif()
    endif()
endforeach()
include(runtime_check.cmake)
