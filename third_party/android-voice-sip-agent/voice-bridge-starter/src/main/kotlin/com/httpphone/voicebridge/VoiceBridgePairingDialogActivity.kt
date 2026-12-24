package com.httpphone.voicebridge

import android.app.Activity
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ResultReceiver
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.RequiresApi
import com.httpphone.voicebridge.adb.AdbNative

/** Redmi-friendly pairing form — switch apps without a fragile overlay. */
@RequiresApi(Build.VERSION_CODES.R)
class VoiceBridgePairingDialogActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var comboField: EditText
    private var pairing = false

    companion object {
        private const val EXTRA_PAIR_PORT = "pair_port"

        fun intent(context: Context, pairPort: Int = 0) =
            android.content.Intent(context, VoiceBridgePairingDialogActivity::class.java)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(EXTRA_PAIR_PORT, pairPort)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        runCatching { AdbNative.ensureLoaded() }
        window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED)
        val pad = (20 * resources.displayMetrics.density).toInt()
        val gap = (10 * resources.displayMetrics.density).toInt()
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        layout.addView(TextView(this).apply {
            text = "Wireless debugging pair"
            textSize = 20f
            setTypeface(typeface, Typeface.BOLD)
        })
        layout.addView(TextView(this).apply {
            text = "1. Open Developer options → Wireless debugging → Pair with pairing code.\n" +
                "2. Leave that small popup open.\n" +
                "3. Type port + code below (example: 46373 972210) and tap Pair."
            textSize = 14f
            setLineSpacing(0f, 1.25f)
        }.also { it.layoutParams = lp(gap) })
        status = TextView(this).apply { textSize = 14f }
        layout.addView(status)
        comboField = EditText(this).apply {
            hint = "Port and code e.g. 46373 972210"
            inputType = android.text.InputType.TYPE_CLASS_TEXT
            minHeight = (52 * resources.displayMetrics.density).toInt()
        }
        layout.addView(comboField)
        layout.addView(btn("Paste from clipboard", gap) { pasteClipboard() })
        layout.addView(btn("Open Pair popup", gap) {
            if (!VoiceBridgeIntents.openWirelessDebugging(this)) {
                startActivity(
                    android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)
                        .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK),
                )
            }
        })
        layout.addView(btn("Pair", gap) { submitPair() })
        setContentView(layout)
        startForegroundService(VoiceBridgePairingService.autoIntent(this))
        if (savedInstanceState == null) {
            val draft = VoiceBridgePrefs.loadPairingDraft(this)
            val hint = intent.getIntExtra(EXTRA_PAIR_PORT, 0).takeIf { it > 0 }
                ?: VoiceBridgePrefs.hintPairPort(this).takeIf { it > 0 }
            val prefill = when {
                draft.first.isNotBlank() && draft.second.isNotBlank() -> "${draft.first} ${draft.second}"
                hint != null && draft.second.isNotBlank() -> "$hint ${draft.second}"
                hint != null -> hint.toString()
                else -> ""
            }
            comboField.setText(prefill)
        } else {
            comboField.setText(savedInstanceState.getString("combo", ""))
        }
        comboField.requestFocus()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString("combo", comboField.text.toString())
    }

    override fun onPause() {
        saveDraft()
        super.onPause()
    }

    private fun saveDraft() {
        VoiceBridgePairingService.parsePortAndCode(comboField.text.toString())?.let { (p, c) ->
            VoiceBridgePrefs.savePairingDraft(this, p.toString(), c)
        }
    }

    private fun pasteClipboard() {
        val clip = getSystemService(ClipboardManager::class.java).primaryClip
        val text = clip?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
        if (text.isBlank()) {
            Toast.makeText(this, "Copy port and code from the popup first", Toast.LENGTH_SHORT).show()
            return
        }
        comboField.setText(text.trim())
        submitPair()
    }

    private fun lp(gap: Int) = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT,
        LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = gap }

    private fun btn(label: String, gap: Int, onClick: () -> Unit) = Button(this).apply {
        text = label
        minHeight = (48 * resources.displayMetrics.density).toInt()
        setOnClickListener { onClick() }
        layoutParams = lp(gap)
    }

    private fun submitPair() {
        if (pairing) return
        val parsed = VoiceBridgePairingService.parsePortAndCode(comboField.text.toString())
        if (parsed == null) {
            status.text = "Enter port and 6-digit code from the Pair popup (space between them)."
            Toast.makeText(this, "Example: 46373 972210", Toast.LENGTH_LONG).show()
            return
        }
        val (p, c) = parsed
        VoiceBridgePrefs.savePairingDraft(this, p.toString(), c)
        pairing = true
        status.text = "Pairing… keep the Android popup open"
        val receiver = object : ResultReceiver(Handler(Looper.getMainLooper())) {
            override fun onReceiveResult(resultCode: Int, resultData: Bundle?) {
                pairing = false
                if (isFinishing || isDestroyed) return
                if (resultCode == VoiceBridgePairingService.RESULT_OK) {
                    VoiceBridge.startHelperIfPossible(applicationContext) { _, _ -> }
                    Toast.makeText(this@VoiceBridgePairingDialogActivity, "Paired — return to HTTPPhone", Toast.LENGTH_LONG).show()
                    finish()
                } else {
                    status.text = resultData?.getString(VoiceBridgePairingService.EXTRA_MESSAGE)
                        ?: VoiceBridgePairingService.pairingErrorMessage(null)
                }
            }
        }
        startForegroundService(VoiceBridgePairingService.autoIntent(this, p))
        startForegroundService(VoiceBridgePairingService.pairIntent(this, p, c, receiver))
    }
}