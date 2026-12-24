package com.httpphone.voicebridge

import android.content.Context
import com.httpphone.voicebridge.adb.AdbKey
import com.httpphone.voicebridge.adb.AdbPairingClient
import com.httpphone.voicebridge.adb.PreferenceAdbKeyStore

internal object VoiceBridgePairing {
    fun pair(context: Context, pairPort: Int, code: String): Result<Unit> = runCatching {
        val app = context.applicationContext
        val key = AdbKey(PreferenceAdbKeyStore(VoiceBridgePrefs.adb(app)), "httpphone")
        check(AdbPairingClient("127.0.0.1", pairPort, code, key).use { it.start() }) { "Pairing rejected" }
    }
}