cmake_minimum_required(VERSION 3.20)
project(OpenDAQChatModule VERSION 0.1.0 LANGUAGES CXX)

find_package(openDAQ 3.49.0 CONFIG REQUIRED)

add_library(chat_module SHARED src/module_dll.cpp
                               src/chat_module_impl.cpp
                               src/chat_fb_impl.cpp
                               src/chat.cpp
                               src/history.cpp
                               src/messages.cpp
)

target_link_libraries(chat_module PRIVATE daq::opendaq ${CMAKE_DL_LIBS})
target_compile_features(chat_module PRIVATE cxx_std_17)
target_compile_definitions(chat_module PRIVATE CHAT_MODULE_VERSION=${PROJECT_VERSION_MAJOR},${PROJECT_VERSION_MINOR},${PROJECT_VERSION_PATCH}
)
if (MSVC)
    target_compile_options(chat_module PRIVATE /utf-8 /bigobj)
    target_compile_definitions(chat_module PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
else()
    target_compile_options(chat_module PRIVATE -Wall)
endif()

# The host process has the openDAQ libraries loaded already, so the module doesn't say where they are.
opendaq_set_module_properties(chat_module ${PROJECT_VERSION_MAJOR} SKIP_INSTALL)
set_target_properties(chat_module PROPERTIES CXX_VISIBILITY_PRESET hidden
                                             VISIBILITY_INLINES_HIDDEN ON
                                             SKIP_BUILD_RPATH ON
                                             LIBRARY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/modules
                                             RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/modules
)
