cmake_minimum_required(VERSION 3.21)
# manifest.json is the one place the version is written; the executable,
# the build info and the packager all read it from here.
file(READ "${CMAKE_CURRENT_SOURCE_DIR}/manifest.json" NOTE_NOTE_MANIFEST)
string(JSON NOTE_NOTE_VERSION GET "${NOTE_NOTE_MANIFEST}" version)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS manifest.json)
project(NoteNote VERSION ${NOTE_NOTE_VERSION} LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
include(GNUInstallDirs)
include(CTest)
# Qt Multimedia is loaded at run time, by QML, to play recordings; without it
# notes still open and edit. Found here only to know whether playback tests run.
find_package(Qt6 6.8 REQUIRED COMPONENTS Quick QuickControls2 Network DBus OPTIONAL_COMPONENTS Multimedia)
configure_file(packaging/build-info.json.in note-note-build.json @ONLY)
file(RELATIVE_PATH NOTE_NOTE_DATA_FROM_BIN "${CMAKE_INSTALL_FULL_BINDIR}" "${CMAKE_INSTALL_FULL_DATADIR}/note-note")

add_library(note-note-theme STATIC
    hosts/standalone/theme/palette.cpp hosts/standalone/theme/palette.h
    hosts/standalone/theme/portalsettings.cpp hosts/standalone/theme/portalsettings.h
    hosts/standalone/theme/desktoptheme.cpp hosts/standalone/theme/desktoptheme.h)
target_link_libraries(note-note-theme PUBLIC Qt6::Gui Qt6::DBus)

# The application as a library: the product executable and the test harness
# (BUILD_TESTING) are two entry points over it. The native text inspector's
# sources are named once (cpp/sources.cmake): the shell's optional module
# and this library are two builds of them.
include(cpp/sources.cmake)
add_library(note-note-app STATIC
    hosts/standalone/application.cpp hosts/standalone/application.h
    hosts/standalone/runtime.cpp hosts/standalone/runtime.h
    hosts/standalone/processbackend.cpp hosts/standalone/processbackend.h
    ${NOTE_NOTE_NATIVE_SOURCES}
)
target_link_libraries(note-note-app PUBLIC Qt6::Quick Qt6::QuickControls2 Qt6::Network note-note-theme)
# The executable knows its resources by their place next to it and by the
# install prefix, never by the tree it was built from: a release binary
# carries nothing about the build machine, and a build-tree run names the
# source tree with `--data-dir`.
target_compile_definitions(note-note-app PUBLIC
    NOTE_NOTE_VERSION="${PROJECT_VERSION}"
    NOTE_NOTE_DATA_FROM_BIN="${NOTE_NOTE_DATA_FROM_BIN}"
    NOTE_NOTE_INSTALL_DATA_DIR="${CMAKE_INSTALL_FULL_DATADIR}/note-note"
)
add_executable(note-note hosts/standalone/main.cpp)
target_link_libraries(note-note PRIVATE note-note-app)
install(TARGETS note-note RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
install(FILES Workspace.qml LICENSE NOTICE.md DESTINATION ${CMAKE_INSTALL_DATADIR}/note-note)
# Runtime data is installed by what it is: the QML, scripts and logos the
# application loads, the fonts, and the licences and notes of what is
# vendored. A source file, a test or a build product in these trees is not
# a runtime file and stays out by that alone; the two directory excludes are
# for generated trees whose contents would otherwise match.
install(DIRECTORY assets design ui plugins extensions services lib
    DESTINATION ${CMAKE_INSTALL_DATADIR}/note-note
    FILES_MATCHING
    PATTERN "__pycache__" EXCLUDE
    PATTERN "graphify-out" EXCLUDE
    PATTERN "*selftest*" EXCLUDE
    PATTERN "*.qml" PATTERN "*.js" PATTERN "*.py" PATTERN "*.json" PATTERN "qmldir"
    PATTERN "*.svg" PATTERN "*.ttf" PATTERN "*.otf"
    PATTERN "*.md" PATTERN "LICENSE*" PATTERN "COPYING*")
install(FILES hosts/standalone/Main.qml hosts/standalone/Backend.qml hosts/standalone/TextInspector.qml
    DESTINATION ${CMAKE_INSTALL_DATADIR}/note-note/hosts/standalone)
install(FILES packaging/desktop/io.github.andreivinca.note-note.desktop DESTINATION ${CMAKE_INSTALL_DATADIR}/applications)
install(FILES packaging/desktop/io.github.andreivinca.note-note.metainfo.xml DESTINATION ${CMAKE_INSTALL_DATADIR}/metainfo)
install(FILES packaging/desktop/io.github.andreivinca.note-note.svg DESTINATION ${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps)

if(BUILD_TESTING)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    find_package(Qt6 6.8 REQUIRED COMPONENTS Test)
    find_program(DBUS_RUN_SESSION dbus-run-session REQUIRED)
    add_executable(document-theme-test tests/document_theme_test.cpp cpp/textlinks.cpp cpp/textlinks.h)
    target_link_libraries(document-theme-test PRIVATE Qt6::Test Qt6::Gui)
    add_test(NAME document-theme COMMAND document-theme-test)
    set_tests_properties(document-theme PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_PLATFORMTHEME=generic")
    add_test(NAME settings COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/services/settings/selftest.py)
    add_test(NAME extensions COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/services/extensions/selftest.py)
    add_executable(theme-test tests/theme_test.cpp)
    target_link_libraries(theme-test PRIVATE Qt6::Test note-note-theme)
    add_test(NAME theme COMMAND ${DBUS_RUN_SESSION} -- $<TARGET_FILE:theme-test>)
    set_tests_properties(theme PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_PLATFORMTHEME=generic" TIMEOUT 60)
    add_executable(native-runtime-test tests/native_runtime_test.cpp
        hosts/standalone/runtime.cpp hosts/standalone/runtime.h)
    target_link_libraries(native-runtime-test PRIVATE Qt6::Test Qt6::Gui)
    add_test(NAME native-runtime COMMAND native-runtime-test)
    set_tests_properties(native-runtime PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_PLATFORMTHEME=generic")
    # The harness runs a QML file of a test's choosing over the application;
    # it is built beside the product and never installed.
    add_executable(note-note-harness tests/harness_main.cpp)
    target_link_libraries(note-note-harness PRIVATE note-note-app)
    add_test(NAME standalone COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/standalone_selftest.py $<TARGET_FILE:note-note>
        --harness $<TARGET_FILE:note-note-harness>)
    # Each transition suite has a harness and a deadline of its own. The
    # names are tests/transition_selftest.py's SUITES, read from it, so a
    # suite added there runs here too.
    execute_process(COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/transition_selftest.py --list-suites
        OUTPUT_VARIABLE transition_suites OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
    string(REPLACE "\n" ";" transition_suites "${transition_suites}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS tests/transition_selftest.py)
    foreach(suite IN LISTS transition_suites)
        add_test(NAME native-transitions-${suite} COMMAND ${Python3_EXECUTABLE}
            ${CMAKE_CURRENT_SOURCE_DIR}/tests/transition_selftest.py --standalone --suite ${suite})
        set_tests_properties(native-transitions-${suite} PROPERTIES
            ENVIRONMENT "NOTE_NOTE_HARNESS=$<TARGET_FILE:note-note-harness>" TIMEOUT 240)
    endforeach()
    add_test(NAME native-extensions COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/extensions_selftest.py)
    add_test(NAME native-tabstrip COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/tabstrip_selftest.py)
    add_test(NAME native-ordering COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/ordering_selftest.py)
    add_test(NAME native-signout COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/signout_selftest.py)
    add_test(NAME onenote-page-order COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/plugins/org.note-note.onenote/page_order_selftest.py)
    add_test(NAME onenote-blank-lines COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/plugins/org.note-note.onenote/blank_lines_selftest.py)
    add_test(NAME onenote-lists COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/plugins/org.note-note.onenote/list_edits_selftest.py)
    add_test(NAME onenote-changes COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/plugins/org.note-note.onenote/changes_selftest.py)
    add_test(NAME onenote-kept-pages COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/plugins/org.note-note.onenote/kept_pages_selftest.py)
    add_test(NAME onenote-audio COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/plugins/org.note-note.onenote/audio_selftest.py)
    if(Qt6Multimedia_FOUND)
        add_test(NAME audio-playback COMMAND ${Python3_EXECUTABLE}
            ${CMAKE_CURRENT_SOURCE_DIR}/tests/audio_selftest.py)
        set_tests_properties(audio-playback PROPERTIES
            ENVIRONMENT "NOTE_NOTE_HARNESS=$<TARGET_FILE:note-note-harness>" TIMEOUT 120)
    endif()
    set_tests_properties(native-extensions PROPERTIES
        ENVIRONMENT "NOTE_NOTE_HARNESS=$<TARGET_FILE:note-note-harness>" TIMEOUT 120)
    set_tests_properties(native-tabstrip PROPERTIES
        ENVIRONMENT "NOTE_NOTE_HARNESS=$<TARGET_FILE:note-note-harness>" TIMEOUT 90)
    set_tests_properties(native-ordering PROPERTIES
        ENVIRONMENT "NOTE_NOTE_HARNESS=$<TARGET_FILE:note-note-harness>" TIMEOUT 60)
    set_tests_properties(native-signout PROPERTIES
        ENVIRONMENT "NOTE_NOTE_HARNESS=$<TARGET_FILE:note-note-harness>" TIMEOUT 90)
endif()
