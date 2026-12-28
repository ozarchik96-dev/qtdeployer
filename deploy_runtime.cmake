cmake_minimum_required(VERSION 3.22)

# Operate only on a staged package. VERIFY_ONLY inspects it after stripping,
# without using the build's Qt, Conan or compiler library directories.
if(NOT IS_ABSOLUTE "${RUNTIME_DIR}" OR NOT IS_DIRECTORY "${RUNTIME_DIR}")
    message(FATAL_ERROR "RUNTIME_DIR must be an absolute package directory: ${RUNTIME_DIR}")
endif()
file(REAL_PATH "${RUNTIME_DIR}" RUNTIME_DIR)
set(lookup_dirs "${RUNTIME_DIR}")
if(NOT VERIFY_ONLY)
    if(NOT IS_ABSOLUTE "${QT_LIB_DIR}" OR NOT IS_DIRECTORY "${QT_LIB_DIR}")
        message(FATAL_ERROR "QT_LIB_DIR must be the selected Qt library directory: ${QT_LIB_DIR}")
    endif()
    foreach(dir IN ITEMS "${QT_LIB_DIR}" ${SEARCH_DIRS})
        if(NOT IS_ABSOLUTE "${dir}")
            message(FATAL_ERROR "Expected an absolute library search path: ${dir}")
        endif()
        file(REAL_PATH "${dir}" dir)
        list(APPEND lookup_dirs "${dir}")
    endforeach()
    list(REMOVE_DUPLICATES lookup_dirs)
endif()

set(CMAKE_GET_RUNTIME_DEPENDENCIES_TOOL objdump)
find_program(CMAKE_GET_RUNTIME_DEPENDENCIES_COMMAND objdump REQUIRED)
set(app "${RUNTIME_DIR}/VerySlot2")
if(WIN32)
    string(APPEND app ".exe")
    file(GLOB_RECURSE libraries "${RUNTIME_DIR}/*.dll")
    # CMake normalizes PE imports to lower case for pre-filters. Exclude by
    # name, not location: a developer's System32 can contain non-OS DLLs.
    set(os_imports
        "^(api|ext)-ms-.*[.]dll$" "^winspool[.]drv$"
        "^(kernel32|kernelbase|ntdll|msvcrt|ucrtbase|advapi32|user32|gdi32|imm32|winmm|version)[.]dll$"
        "^(shell32|shlwapi|shcore|ole32|oleaut32|combase|comctl32|comdlg32|rpcrt4|propsys|uxtheme)[.]dll$"
        "^(dwmapi|dwrite|d2d1|d3d9|d3d11|d3dcompiler_47|dxgi|opengl32|glu32|gdiplus|windowscodecs)[.]dll$"
        "^(crypt32|bcrypt|ncrypt|secur32|wintrust|ws2_32|wsock32|dnsapi|iphlpapi|netapi32|winhttp|wininet)[.]dll$"
        "^(userenv|wtsapi32|psapi|dbghelp|setupapi|cfgmgr32|mpr|normaliz|wldap32|hid|winusb|usp10)[.]dll$"
    )
    # Nested DLLs also load imports from the executable directory.
    set(search_args DIRECTORIES ${lookup_dirs})
elseif(CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
    file(GLOB_RECURSE libraries "${RUNTIME_DIR}/*.so" "${RUNTIME_DIR}/*.so.*")
    set(os_imports
        "^ld-linux-x86-64[.]so[.]2$"
        "^lib(c|m)[.]so[.]6$" "^libpthread[.]so[.]0$" "^lib(dl|resolv)[.]so[.]2$"
        "^lib(rt|util|mvec|anl|nsl)[.]so[.]1$"
        "^lib(GL|EGL|vulkan)[.]so[.]1$" "^lib(GLX|GLdispatch|OpenGL)[.]so[.]0$" "^libGLESv2[.]so[.]2$"
    )
    # DIRECTORIES is tried *after* the system cache on ELF. Give ldconfig
    # our ordered directories first, also for transitive imports. CMake adds
    # -v -N -X (read only). With -n and no dirs, only ELF RPATHs can resolve.
    find_program(ldconfig ldconfig PATHS /sbin /usr/sbin REQUIRED)
    if(VERIFY_ONLY)
        set(CMAKE_LDCONFIG_COMMAND "${ldconfig}" -n)
    else()
        set(CMAKE_LDCONFIG_COMMAND "${ldconfig}" ${lookup_dirs})
        find_program(patchelf patchelf REQUIRED)
    endif()
else()
    message(FATAL_ERROR "Unsupported runtime platform: ${CMAKE_HOST_SYSTEM_NAME}")
endif()

if(NOT EXISTS "${app}")
    message(FATAL_ERROR "Missing staged executable: ${app}")
endif()
foreach(binary IN ITEMS "${app}" ${libraries})
    if(IS_SYMLINK "${binary}")
        file(READ_SYMLINK "${binary}" target)
        file(REAL_PATH "${binary}" resolved)
        cmake_path(IS_PREFIX RUNTIME_DIR "${resolved}" internal)
        if(IS_ABSOLUTE "${target}" OR NOT internal OR NOT EXISTS "${resolved}")
            message(FATAL_ERROR "Non-relocatable runtime link: ${binary} -> ${target}")
        endif()
    endif()
endforeach()

# Leaving the unresolved and conflicting output variables unset makes both
# conditions fatal. Plugins are roots even when no binary links to them.
file(GET_RUNTIME_DEPENDENCIES
    RESOLVED_DEPENDENCIES_VAR dependencies
    EXECUTABLES "${app}"
    LIBRARIES ${libraries}
    ${search_args}
    PRE_EXCLUDE_REGEXES ${os_imports}
)
foreach(dep IN LISTS dependencies)
    file(REAL_PATH "${dep}" resolved)
    cmake_path(IS_PREFIX RUNTIME_DIR "${resolved}" internal)
    if(internal)
        continue()
    endif()
    if(VERIFY_ONLY)
        message(FATAL_ERROR "Dependency resolved outside the package: ${dep}")
    endif()
    get_filename_component(name "${dep}" NAME)
    if(name MATCHES "^(libQt5.*[.]so.*|[Qq][Tt]5.*[.][Dd][Ll][Ll])$")
        file(REAL_PATH "${QT_LIB_DIR}/${name}" selected)
        if(NOT selected STREQUAL resolved)
            message(FATAL_ERROR "Expected ${name} from ${QT_LIB_DIR}, found ${dep}")
        endif()
    endif()
    set(dest "${RUNTIME_DIR}/${name}")
    if(EXISTS "${dest}")
        message(FATAL_ERROR "Dependency ${dep} conflicts with ${dest}")
    endif()
    # Materialize the target under the imported name, never an SDK symlink.
    file(COPY_FILE "${resolved}" "${dest}")
    list(APPEND libraries "${dest}")
endforeach()

if(NOT WIN32 AND NOT VERIFY_ONLY)
    # DT_RUNPATH is not inherited: each library needs its own path back to
    # the app, and plugin-private dependencies can live beside their caller.
    foreach(binary IN ITEMS "${app}" ${libraries})
        if(IS_SYMLINK "${binary}")
            continue()
        endif()
        # The SDK or Conan cache may have supplied read-only libraries.
        set(mode OWNER_READ OWNER_WRITE GROUP_READ WORLD_READ)
        if(binary STREQUAL app)
            list(APPEND mode OWNER_EXECUTE GROUP_EXECUTE WORLD_EXECUTE)
        endif()
        file(CHMOD "${binary}" PERMISSIONS ${mode})
        get_filename_component(dir "${binary}" DIRECTORY)
        set(runpath "$ORIGIN")
        if(NOT dir STREQUAL RUNTIME_DIR)
            file(RELATIVE_PATH back "${dir}" "${RUNTIME_DIR}")
            string(APPEND runpath ":$ORIGIN/${back}")
        endif()
        execute_process(COMMAND "${patchelf}" --set-rpath "${runpath}" "${binary}"
                        COMMAND_ERROR_IS_FATAL ANY)
    endforeach()
endif()
