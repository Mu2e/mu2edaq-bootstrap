# CMakeLists.txt -- mu2edaq-bootstrap
#
# Thin on purpose: nothing is compiled. The login runtime is POSIX sh, tcsh and one bash helper,
# installed into each DAQ account by runtime/bin/mu2edaq-dotfiles from a signed git tag; the fleet
# tools are Python 3.9 (stdlib + PyYAML). CMake gives the project the same configure / test /
# install interface as the other Mu2e DAQ packages:
#
#   cmake -S . -B build                                  # configure
#   cmake --build build                                  # nothing to compile; target "venv" runs ./bootstrap.sh
#   ctest --test-dir build --output-on-failure           # pytest, shellcheck, mandoc, render checks
#   ctest --test-dir build -L quick                      # tests/unit and the static checks only
#   cmake --install build --prefix ~/.local              # operator copy + man pages (~/.local/share/man)
#
# Layout produced by "cmake --install" (operator side only; it does NOT install the login
# environment into an account, see INSTALL.md):
#
#   <prefix>/bin/mu2edaq-dotfiles-{deploy,report}        symlinks to the launchers below
#   <prefix>/share/mu2edaq-bootstrap/                    bin/ runtime/ share/ config/ src/ home/ ssh/
#                                                        keys/ tools/ VERSION (the launchers find src/)
#   <prefix>/share/man/man{1,3,5,7}/                     the man pages
#   <prefix>/share/doc/mu2edaq-bootstrap/                README, INSTALL, CHANGELOG, docs/*.md
#
# An installed copy is not a git checkout: pass --checkout DIR (a clone of the release
# repository) and --runs-dir DIR to mu2edaq-dotfiles-deploy.
#
# Cache variables: MU2EDAQ_PYTHON (interpreter for the tests; default ./venv/bin/python, else
# python3 >= 3.9), MU2EDAQ_PYTEST_ARGS (extra pytest arguments, default "-ra").

cmake_minimum_required(VERSION 3.16)

file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/VERSION" MU2EDAQ_VERSION LIMIT_COUNT 1)
string(STRIP "${MU2EDAQ_VERSION}" MU2EDAQ_VERSION)
if(NOT MU2EDAQ_VERSION MATCHES "^[0-9]+\\.[0-9]+\\.[0-9]+$")
    message(FATAL_ERROR "VERSION must be X.Y.Z, found '${MU2EDAQ_VERSION}'")
endif()

project(mu2edaq-bootstrap
        VERSION ${MU2EDAQ_VERSION}
        DESCRIPTION "Managed, signed login environment of the Mu2e DAQ group accounts"
        LANGUAGES NONE)

# GNUInstallDirs cannot derive the library directory without a language; nothing here is a library.
set(CMAKE_INSTALL_LIBDIR "lib" CACHE PATH "Object code libraries (unused: nothing is compiled)")
include(GNUInstallDirs)
include(CTest)

if(WIN32)
    message(WARNING "mu2edaq-bootstrap targets the Linux DAQ cluster; the operator tools run on Linux "
                    "and macOS (Windows 11: use WSL). Tests are not supported natively on Windows.")
endif()

set(MU2EDAQ_SHAREDIR "${CMAKE_INSTALL_DATADIR}/mu2edaq-bootstrap")

# --------------------------------------------------------------------------------------------
# Python for the tests and the venv target
# --------------------------------------------------------------------------------------------
# _mu2edaq_py_usable(PY OUT): OUT is TRUE when PY is Python >= 3.9 and imports yaml and pytest.
function(_mu2edaq_py_usable _py _out)
    execute_process(COMMAND "${_py}" -c "import sys, yaml, pytest; sys.exit(sys.version_info < (3, 9))"
                    RESULT_VARIABLE _rc OUTPUT_QUIET ERROR_QUIET)
    if(_rc EQUAL 0)
        set(${_out} TRUE PARENT_SCOPE)
    else()
        set(${_out} FALSE PARENT_SCOPE)
    endif()
endfunction()

# The default, in order: ./venv/bin/python (./bootstrap.sh); the first python3 on PATH when it is
# >= 3.9 with PyYAML and pytest; else what FindPython3 finds. FindPython3 alone takes the newest
# interpreter it sees (on macOS a framework build first), which may have neither module.
set(_mu2edaq_py_default "")
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/venv/bin/python")
    set(_mu2edaq_py_default "${CMAKE_CURRENT_SOURCE_DIR}/venv/bin/python")
else()
    find_program(MU2EDAQ_PATH_PYTHON3 NAMES python3 DOC "the python3 on PATH (ctest default when usable)")
    if(MU2EDAQ_PATH_PYTHON3)
        _mu2edaq_py_usable("${MU2EDAQ_PATH_PYTHON3}" _mu2edaq_path_py_ok)
        if(_mu2edaq_path_py_ok)
            set(_mu2edaq_py_default "${MU2EDAQ_PATH_PYTHON3}")
        endif()
    endif()
    if(NOT _mu2edaq_py_default)
        find_package(Python3 3.9 COMPONENTS Interpreter)
        if(Python3_FOUND)
            set(_mu2edaq_py_default "${Python3_EXECUTABLE}")
        else()
            set(_mu2edaq_py_default "python3")
            message(WARNING "No Python >= 3.9 found: run ./bootstrap.sh, or set -DMU2EDAQ_PYTHON=...")
        endif()
    endif()
endif()
set(MU2EDAQ_PYTHON "${_mu2edaq_py_default}" CACHE FILEPATH "Python >= 3.9 with PyYAML and pytest")
_mu2edaq_py_usable("${MU2EDAQ_PYTHON}" _mu2edaq_py_ok)
if(NOT _mu2edaq_py_ok)
    message(WARNING "MU2EDAQ_PYTHON=${MU2EDAQ_PYTHON} is not Python >= 3.9 with PyYAML and pytest: the ctest "
                    "pytest and render tests will fail. Run ./bootstrap.sh, or set -DMU2EDAQ_PYTHON=...")
endif()
message(STATUS "Python for the tests: ${MU2EDAQ_PYTHON}")
set(MU2EDAQ_PYTEST_ARGS "-ra" CACHE STRING "Extra pytest arguments for the ctest pytest tests")
separate_arguments(_mu2edaq_pytest_args UNIX_COMMAND "${MU2EDAQ_PYTEST_ARGS}")

add_custom_target(venv
    COMMAND "${CMAKE_CURRENT_SOURCE_DIR}/bootstrap.sh"
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    COMMENT "Creating ./venv with ./bootstrap.sh (pip install -e '.[dev]')"
    USES_TERMINAL)

# --------------------------------------------------------------------------------------------
# Install
# --------------------------------------------------------------------------------------------
set(_mu2edaq_excludes
    PATTERN "__pycache__" EXCLUDE
    PATTERN "*.pyc" EXCLUDE
    PATTERN "*.egg-info" EXCLUDE
    PATTERN ".DS_Store" EXCLUDE)
foreach(_dir bin runtime share config src home ssh keys tools)
    install(DIRECTORY "${_dir}/" DESTINATION "${MU2EDAQ_SHAREDIR}/${_dir}"
            USE_SOURCE_PERMISSIONS ${_mu2edaq_excludes})
endforeach()
install(FILES VERSION LICENSE pyproject.toml DESTINATION "${MU2EDAQ_SHAREDIR}")

# The launchers resolve symlinks to find <share>/mu2edaq-bootstrap/src.
foreach(_tool mu2edaq-dotfiles-deploy mu2edaq-dotfiles-report)
    install(CODE "
        set(_bin \"\$ENV{DESTDIR}\${CMAKE_INSTALL_PREFIX}/${CMAKE_INSTALL_BINDIR}\")
        set(_dst \"\$ENV{DESTDIR}\${CMAKE_INSTALL_PREFIX}/${MU2EDAQ_SHAREDIR}/bin/${_tool}\")
        file(MAKE_DIRECTORY \"\${_bin}\")
        file(RELATIVE_PATH _rel \"\${_bin}\" \"\${_dst}\")
        file(REMOVE \"\${_bin}/${_tool}\")
        file(CREATE_LINK \"\${_rel}\" \"\${_bin}/${_tool}\" SYMBOLIC)
        message(STATUS \"Installing: \${_bin}/${_tool} -> \${_rel}\")
    ")
endforeach()

foreach(_sec 1 3 5 7)
    file(GLOB _pages "${CMAKE_CURRENT_SOURCE_DIR}/man/man${_sec}/*.${_sec}")
    install(FILES ${_pages} DESTINATION "${CMAKE_INSTALL_MANDIR}/man${_sec}")
endforeach()
# The shell commands documented in mu2edaq-identity(1).
foreach(_alias mu2e-identity mu2e-krb mu2e-vault-login mu2e-whoami)
    install(FILES man/man1/mu2edaq-identity.1 DESTINATION "${CMAKE_INSTALL_MANDIR}/man1"
            RENAME "${_alias}.1")
endforeach()

install(FILES README.md INSTALL.md CHANGELOG.md DESTINATION "${CMAKE_INSTALL_DOCDIR}")
install(DIRECTORY docs/ DESTINATION "${CMAKE_INSTALL_DOCDIR}"
        FILES_MATCHING PATTERN "*.md" PATTERN "rollout" EXCLUDE PATTERN "mega-review" EXCLUDE)

# --------------------------------------------------------------------------------------------
# Tests (ctest). Labels: quick (seconds to a few minutes), full (the shell and integration suites).
# The pytest layers together are the whole suite; "ctest -L quick" is the fast loop.
# --------------------------------------------------------------------------------------------
if(BUILD_TESTING)
    set(_src "${CMAKE_CURRENT_SOURCE_DIR}")

    add_test(NAME pytest-unit
             COMMAND "${MU2EDAQ_PYTHON}" -m pytest ${_mu2edaq_pytest_args} tests/unit
             WORKING_DIRECTORY "${_src}")
    set_tests_properties(pytest-unit PROPERTIES LABELS "quick;pytest" TIMEOUT 1800)
    foreach(_layer shell fleet integration)
        add_test(NAME pytest-${_layer}
                 COMMAND "${MU2EDAQ_PYTHON}" -m pytest ${_mu2edaq_pytest_args} tests/${_layer}
                 WORKING_DIRECTORY "${_src}")
        set_tests_properties(pytest-${_layer} PROPERTIES LABELS "full;pytest" TIMEOUT 5400)
    endforeach()

    # The CI shellcheck job, verbatim.
    find_program(SHELLCHECK_EXECUTABLE shellcheck)
    add_test(NAME shellcheck
             COMMAND "${MU2EDAQ_PYTHON}" tests/helpers/shellfiles.py --shellcheck
                     runtime home share/remote tests/fakes tests/container
             WORKING_DIRECTORY "${_src}")
    set_tests_properties(shellcheck PROPERTIES LABELS "quick;lint" TIMEOUT 600)
    if(NOT SHELLCHECK_EXECUTABLE)
        set_tests_properties(shellcheck PROPERTIES DISABLED TRUE)
        message(STATUS "shellcheck not found: the shellcheck test is disabled")
    endif()

    # The CI mandoc job (-W warning), and the mega-review groff check, on every page.
    file(GLOB _all_pages "${_src}/man/man*/*.[1-9]")
    list(SORT _all_pages)
    find_program(MANDOC_EXECUTABLE mandoc)
    add_test(NAME mandoc-lint COMMAND "${MANDOC_EXECUTABLE}" -T lint -W warning ${_all_pages})
    set_tests_properties(mandoc-lint PROPERTIES LABELS "quick;lint" TIMEOUT 300)
    if(NOT MANDOC_EXECUTABLE)
        set_tests_properties(mandoc-lint PROPERTIES DISABLED TRUE)
        message(STATUS "mandoc not found: the mandoc-lint test is disabled")
    endif()
    find_program(GROFF_EXECUTABLE groff)
    if(GROFF_EXECUTABLE)
        foreach(_page ${_all_pages})
            file(RELATIVE_PATH _rel "${_src}" "${_page}")
            add_test(NAME "groff:${_rel}" COMMAND "${GROFF_EXECUTABLE}" -mandoc -Tutf8 -ww -z "${_page}")
            set_tests_properties("groff:${_rel}" PROPERTIES LABELS "quick;lint" TIMEOUT 60
                                 FAIL_REGULAR_EXPRESSION "warning|error")
        endforeach()
    endif()

    # The CI render-config job: generated files, tracker and fingerprint table are current.
    add_test(NAME render-config-check COMMAND "${MU2EDAQ_PYTHON}" tools/render-config.py --check -q
             WORKING_DIRECTORY "${_src}")
    add_test(NAME render-tracker-check COMMAND "${MU2EDAQ_PYTHON}" tools/render-tracker.py --check
             WORKING_DIRECTORY "${_src}")
    add_test(NAME legacy-fingerprints-validate
             COMMAND "${MU2EDAQ_PYTHON}" tools/gen-legacy-fingerprints.py --validate
             WORKING_DIRECTORY "${_src}")
    set_tests_properties(render-config-check render-tracker-check legacy-fingerprints-validate
                         PROPERTIES LABELS "quick;lint" TIMEOUT 300)
endif()
