package com.httpphone.voicebridge

import android.app.Activity
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.annotation.RequiresApi

/** MIUI-safe instructions — pairing via notification, not switching apps. */
@RequiresApi(Build.VERSION_CODES.R)
class VoiceBridgeQuickPairActivity : Activity() {
    companion object {
        fun intent(context: android.content.Context) =
            android.content.Intent(context, VoiceBridgeQuickPairActivity::class.java)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED)
        val pad = (20 * resources.displayMetrics.density).toInt()
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        layout.addView(TextView(this).apply {
            text = "Connect voice"
            textSize = 22f
            setTypeface(typeface, Typeface.BOLD)
        })
        if (!VoiceBridgeIntents.wirelessDebuggingOn(this)) {
            layout.addView(TextView(this).apply {
                text = "Wireless debugging is OFF — turn it ON first (Developer options)."
                textSize = 16f
                setTypeface(typeface, Typeface.BOLD)
            })
        }
        if (VoiceBridge.wirelessPaired(this)) {
            layout.addView(TextView(this).apply {
                text =
                    "httpphone is already in Paired devices. You do not need a pairing code.\n\n" +
                    "1. Keep Wireless debugging ON.\n" +
                    "2. Note the port on IP address & Port (e.g. :43325).\n" +
                    "3. Tap Reconnect below.\n" +
                    "4. If it fails, swipe down → HTTPPhone notification → Connect port → type that port only."
                textSize = 15f
                setLineSpacing(0f, 1.2f)
            })
            layout.addView(Button(this).apply {
                text = "Reconnect voice helper"
                setOnClickListener {
                    startForegroundService(VoiceBridgePairingService.reconnectIntent(this@VoiceBridgeQuickPairActivity))
                    finish()
                }
            })
        } else {
            layout.addView(TextView(this).apply {
                text =
                    "First-time pair only:\n\n" +
                    "1. Tap Open Pair popup.\n" +
                    "2. Leave the small popup open (port + 6-digit code).\n" +
                    "3. Swipe down — do NOT open HTTPPhone.\n" +
                    "4. Tap Code only on the HTTPPhone notification.\n" +
                    "5. Type the 6 digits from the popup."
                textSize = 15f
                setLineSpacing(0f, 1.2f)
            })
            layout.addView(Button(this).apply {
                text = "Open Pair popup"
                setOnClickListener {
                    startForegroundService(VoiceBridgePairingService.oneTapIntent(this@VoiceBridgeQuickPairActivity))
                    VoiceBridgeIntents.openWirelessDebugging(this@VoiceBridgeQuickPairActivity)
                }
            })
        }
        layout.addView(TextView(this).apply {
            text =
                "MIUI: If Forget paired device does nothing, turn Wireless debugging OFF then ON, " +
                "or Developer options → Revoke USB debugging authorizations, then use Reset keys below."
            textSize = 13f
            setLineSpacing(0f, 1.15f)
        })
        layout.addView(Button(this).apply {
            text = "Reset keys & pair again"
            setOnClickListener {
                VoiceBridge.resetWirelessPairing(this@VoiceBridgeQuickPairActivity)
                startForegroundService(VoiceBridgePairingService.oneTapIntent(this@VoiceBridgeQuickPairActivity))
                VoiceBridgeIntents.openWirelessDebugging(this@VoiceBridgeQuickPairActivity)
            }
        })
        layout.addView(Button(this).apply {
            text = "Close"
            setOnClickListener { finish() }
        })
        setContentView(layout)
    }
}