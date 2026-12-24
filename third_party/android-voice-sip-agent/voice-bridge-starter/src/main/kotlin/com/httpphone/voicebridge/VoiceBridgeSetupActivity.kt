package com.httpphone.voicebridge

import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.RequiresApi
import android.app.Activity
import com.httpphone.voicebridge.adb.AdbNative
import rikka.shizuku.Shizuku

/** Pairing UI when Enable voice still needs wireless-debug authorization. */
@RequiresApi(Build.VERSION_CODES.R)
class VoiceBridgeSetupActivity : Activity() {
    private lateinit var status: TextView

    companion object {
        fun intent(context: Context) =
            Intent(context, VoiceBridgeSetupActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        runCatching { AdbNative.ensureLoaded() }
        val pad = (20 * resources.displayMetrics.density).toInt()
        val gap = (12 * resources.displayMetrics.density).toInt()
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        status = TextView(this).apply {
            textSize = 15f
            setLineSpacing(0f, 1.25f)
        }
        layout.addView(TextView(this).apply {
            text = "Enable voice"
            textSize = 20f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, 0, 0, gap)
        })
        layout.addView(status)
        layout.addView(primaryButton("Continue pairing") {
            startForegroundService(VoiceBridgePairingService.autoIntent(this))
            if (VoiceBridgePairingOverlay.canDraw(this)) {
                VoiceBridgePairingOverlay.show(this, VoiceBridgePrefs.hintPairPort(this))
            }
            Toast.makeText(
                this,
                "Keep Pair with pairing code open. Notification → Pair now → port and 6-digit code.",
                Toast.LENGTH_LONG,
            ).show()
            if (!VoiceBridgeIntents.openWirelessDebugging(this)) openDevSettings()
            moveTaskToBack(true)
        }.also { it.layoutParams = lp(gap) })
        layout.addView(primaryButton("Retry helper connection") { retryStart() }.also { it.layoutParams = lp(gap) })
        setContentView(layout)
        refreshStatus()
    }

    override fun onResume() {
        super.onResume()
        refreshStatus()
    }

    private fun refreshStatus() {
        val helper = VoiceBridge.isHelperRunning()
        val ping = runCatching { Shizuku.pingBinder() }.getOrDefault(false)
        status.text = when {
            helper && ping -> "Helper running. Return to HTTPPhone — voice should show ready when SIP registers."
            helper -> "Helper process up; finishing privileged link…"
            else -> "Needs wireless debugging pair once. Tap Continue pairing, enter code from the notification shade."
        }
    }

    private fun retryStart() {
        VoiceBridge.startHelperIfPossible(this) { ok, detail ->
            runOnUiThread {
                Toast.makeText(this, if (ok) "Helper started" else detail, Toast.LENGTH_LONG).show()
                refreshStatus()
            }
        }
    }

    private fun openDevSettings() {
        Toast.makeText(this, "Open Settings → Developer options → Wireless debugging", Toast.LENGTH_LONG).show()
    }

    private fun primaryButton(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        setOnClickListener { onClick() }
    }

    private fun lp(bottom: Int) = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT,
        LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { bottomMargin = bottom }
}