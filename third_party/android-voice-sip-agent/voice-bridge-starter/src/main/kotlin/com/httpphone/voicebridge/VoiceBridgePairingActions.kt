package com.httpphone.voicebridge

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ResultReceiver

internal object VoiceBridgePairingActions {
    fun submit(
        context: Context,
        pairPort: Int,
        code: String,
        onDone: (ok: Boolean, message: String) -> Unit,
    ) {
        val receiver = object : ResultReceiver(Handler(Looper.getMainLooper())) {
            override fun onReceiveResult(resultCode: Int, resultData: Bundle?) {
                val msg = resultData?.getString(VoiceBridgePairingService.EXTRA_MESSAGE)
                    ?: VoiceBridgePairingService.pairingErrorMessage(null)
                if (resultCode == VoiceBridgePairingService.RESULT_OK) {
                    VoiceBridge.startHelperIfPossible(context.applicationContext) { _, _ -> }
                    onDone(true, msg)
                } else {
                    onDone(false, msg)
                }
            }
        }
        context.startForegroundService(VoiceBridgePairingService.pairIntent(context, pairPort, code, receiver))
    }
}