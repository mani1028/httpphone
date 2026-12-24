package com.httpphone.voicebridge

import android.content.Context
import android.content.Intent
import android.graphics.PixelFormat
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.Editable
import android.text.TextWatcher
import android.view.ContextThemeWrapper
import android.view.Gravity
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.RequiresApi

/** Draw-over-other-apps code entry so the Android pairing popup can stay open. */
@RequiresApi(Build.VERSION_CODES.R)
object VoiceBridgePairingOverlay {
    private val main = Handler(Looper.getMainLooper())
    @Volatile
    private var attached = false
    private var pairing = false
    private var portField: EditText? = null
    private var codeField: EditText? = null
    private var status: TextView? = null
    private var windowManager: WindowManager? = null
    private var host: LinearLayout? = null

    fun canDraw(context: Context): Boolean =
        Settings.canDrawOverlays(context.applicationContext)

    fun requestPermission(context: Context) {
        context.startActivity(
            Intent(
                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:${context.packageName}"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    fun show(context: Context, hintPort: Int = 0) {
        val app = context.applicationContext
        if (!canDraw(app)) {
            Toast.makeText(app, "Allow “Display over other apps” for HTTPPhone first", Toast.LENGTH_LONG).show()
            requestPermission(context)
            return
        }
        main.post {
            if (attached) {
                refreshPort()
                focusCode()
                return@post
            }
            attach(app, hintPort)
        }
    }

    fun hide() {
        main.post {
            if (!attached) return@post
            windowManager?.removeView(host)
            windowManager = null
            host = null
            portField = null
            codeField = null
            status = null
            attached = false
        }
    }

    private fun attach(app: Context, hintPort: Int) {
        val wm = app.getSystemService(WindowManager::class.java)
        val themed = ContextThemeWrapper(app, android.R.style.Theme_DeviceDefault_Light_Dialog)
        val density = app.resources.displayMetrics.density
        val pad = (12 * density).toInt()
        val layout = LinearLayout(themed).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
            setBackgroundColor(0xF5FFFFFF.toInt())
            isFocusable = true
            isFocusableInTouchMode = true
        }
        layout.addView(TextView(themed).apply {
            text = "HTTPPhone — keep Android’s pairing popup open"
            textSize = 14f
        })
        status = TextView(themed).apply { textSize = 12f }
        layout.addView(status)
        val row = LinearLayout(themed).apply { orientation = LinearLayout.HORIZONTAL }
        portField = EditText(themed).apply {
            hint = "Port"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            isFocusableInTouchMode = true
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 0.4f)
        }
        codeField = EditText(themed).apply {
            hint = "6-digit code"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            isFocusableInTouchMode = true
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 0.6f).apply {
                marginStart = pad / 2
            }
        }
        row.addView(portField)
        row.addView(codeField)
        layout.addView(row)
        val btnRow = LinearLayout(themed).apply { orientation = LinearLayout.HORIZONTAL }
        btnRow.addView(Button(themed).apply {
            text = "Pair"
            setOnClickListener { tryPair(app) }
        }.also { it.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) })
        btnRow.addView(Button(themed).apply {
            text = "Hide"
            setOnClickListener { hide() }
        }.also { it.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = pad / 2 } })
        layout.addView(btnRow)
        val draft = VoiceBridgePrefs.loadPairingDraft(app)
        val hint = hintPort.takeIf { it > 0 } ?: VoiceBridgePrefs.hintPairPort(app)
        portField?.setText(when {
            hint > 0 -> hint.toString()
            draft.first.isNotBlank() -> draft.first
            else -> ""
        })
        codeField?.setText(draft.second)
        codeField?.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                val c = VoiceBridgePairingService.normalizePairCode(s?.toString().orEmpty())
                val p = portField?.text?.toString()?.toIntOrNull()
                if (c != null && p != null && p > 0 && !pairing) {
                    main.removeCallbacks(autoPairRunnable)
                    main.postDelayed(autoPairRunnable, 450)
                }
            }
        })
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            type,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_DIM_BEHIND,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.BOTTOM
            dimAmount = 0.15f
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE
        }
        wm.addView(layout, lp)
        windowManager = wm
        host = layout
        attached = true
        app.startForegroundService(VoiceBridgePairingService.autoIntent(app, hint))
        refreshPort()
        focusCode()
    }

    private fun focusCode() {
        val field = codeField ?: return
        field.post {
            field.requestFocus()
            val imm = field.context.getSystemService(InputMethodManager::class.java)
            imm.showSoftInput(field, InputMethodManager.SHOW_FORCED)
        }
    }

    private val autoPairRunnable = Runnable {
        val app = host?.context?.applicationContext ?: return@Runnable
        tryPair(app)
    }

    private fun refreshPort() {
        val hint = VoiceBridgePrefs.hintPairPort(host?.context ?: return)
        if (hint > 0 && portField?.text.isNullOrBlank()) portField?.setText(hint.toString())
    }

    private fun tryPair(app: Context) {
        if (pairing) return
        val p = portField?.text?.toString()?.toIntOrNull()
        val c = VoiceBridgePairingService.normalizePairCode(codeField?.text?.toString().orEmpty())
        if (c != null && (p == null || p <= 0)) {
            VoiceBridgePrefs.saveCodeOnly(app, c)
            status?.text = "Code saved — open Pair popup; HTTPPhone will connect when port appears"
            app.startForegroundService(VoiceBridgePairingService.autoIntent(app))
            return
        }
        if (p == null || c == null) {
            status?.text = "Need port + 6 digits from the open popup"
            return
        }
        VoiceBridgePrefs.savePairingDraft(app, p.toString(), c)
        pairing = true
        status?.text = "Pairing…"
        VoiceBridgePairingActions.submit(app, p, c) { ok, message ->
            pairing = false
            status?.text = message
            if (ok) {
                Toast.makeText(app, "Paired", Toast.LENGTH_SHORT).show()
                hide()
            }
        }
    }
}