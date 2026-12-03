if(NOT TARGET fbjni::fbjni)
add_library(fbjni::fbjni SHARED IMPORTED)
set_target_properties(fbjni::fbjni PROPERTIES
    IMPORTED_LOCATION "/private/var/folders/9d/471_m0fn2x5fd29q8q8sf9dm0000gn/T/cursor-sandbox-cache/76579ee08978784ae4946021608d775d/gradle/caches/9.4.1/transforms/d9cd681e73f552020dc6884beb2fdec5/transformed/fbjni-0.7.0/prefab/modules/fbjni/libs/android.arm64-v8a/libfbjni.so"
    INTERFACE_INCLUDE_DIRECTORIES "/private/var/folders/9d/471_m0fn2x5fd29q8q8sf9dm0000gn/T/cursor-sandbox-cache/76579ee08978784ae4946021608d775d/gradle/caches/9.4.1/transforms/d9cd681e73f552020dc6884beb2fdec5/transformed/fbjni-0.7.0/prefab/modules/fbjni/include"
    INTERFACE_LINK_LIBRARIES ""
)
endif()

