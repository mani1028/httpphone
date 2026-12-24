package com.httpphone.voicebridge.adb

/** Load libadb once on a stable thread — concurrent JNI_OnLoad crashes the process on some devices. */
internal object AdbNative {
    @Volatile
    private var loaded = false

    @Synchronized
    fun ensureLoaded() {
        if (loaded) return
        System.loadLibrary("adb")
        loaded = true
    }
}