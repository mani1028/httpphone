package com.httpphone.voicebridge

import android.os.Build

internal object VoiceBridgeDevices {
    /** Full-screen pairing form works better than draw-over on MIUI / Redmi. */
    fun preferPairingForm(): Boolean = isEmulator() || isXiaomiFamily()

    fun isXiaomiFamily(): Boolean {
        val m = Build.MANUFACTURER.orEmpty()
        val b = Build.BRAND.orEmpty()
        return m.equals("Xiaomi", true) || b.equals("Redmi", true) || b.equals("POCO", true) ||
            m.equals("POCO", true)
    }

    fun isEmulator(): Boolean {
        val fingerprint = Build.FINGERPRINT
        val model = Build.MODEL
        val product = Build.PRODUCT
        val hardware = Build.HARDWARE
        return fingerprint.startsWith("generic")
            || fingerprint.lowercase().contains("emulator")
            || model.contains("google_sdk", ignoreCase = true)
            || model.contains("Emulator", ignoreCase = true)
            || model.contains("Android SDK built for", ignoreCase = true)
            || model.contains("sdk_gphone", ignoreCase = true)
            || product.contains("sdk", ignoreCase = true)
            || product.contains("emulator", ignoreCase = true)
            || hardware.contains("goldfish", ignoreCase = true)
            || hardware.contains("ranchu", ignoreCase = true)
    }
}