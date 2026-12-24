package com.httpphone.gateway

import android.graphics.Typeface
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import android.widget.ArrayAdapter
import android.app.Activity
import android.view.ViewGroup
import android.widget.Toast
import org.json.JSONObject
import java.util.UUID

/**
 * Native voice test dialer: places sim_sip or handset calls via the paired phone token.
 * Two-way audio uses the built-in SIP dialer (not the browser WebRTC SIP dialer).
 */
class AppVoiceDialerActivity : Activity() {
    private lateinit var statusView: TextView
    private lateinit var numberField: EditText
    private lateinit var providerSpinner: Spinner
    private var busy = false

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val prefs = PhoneSettings.prefs(this)
        val server = prefs.getString("server", "")?.trim().orEmpty()
        if (!WorkspaceOrigin.allows(android.net.Uri.parse(server))) {
            finish()
            return
        }
        val pad = (resources.displayMetrics.density * 16).toInt()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        }
        root.addView(TextView(this).apply {
            text = "HTTPPhone voice dialer"
            textSize = 20f
            setTypeface(typeface, Typeface.BOLD)
        })
        root.addView(TextView(this).apply {
            text = server
            textSize = 13f
            setPadding(0, pad / 4, 0, pad)
        })
        statusView = TextView(this).apply {
            text = "Ready — start the gateway, then check the Dialer tab for SIP registration."
            textSize = 14f
            setPadding(0, 0, 0, pad)
        }
        root.addView(statusView)
        numberField = EditText(this).apply {
            hint = "+1234567890"
            inputType = InputType.TYPE_CLASS_PHONE
        }
        root.addView(numberField)
        providerSpinner = Spinner(this)
        providerSpinner.adapter = ArrayAdapter(
            this, android.R.layout.simple_spinner_dropdown_item,
            listOf("SIM bridge (sim_sip)", "Cellular only (handset)"),
        )
        root.addView(providerSpinner)
        val call = Button(this).apply {
            text = "Place test call"
            setOnClickListener { placeCall(server) }
        }
        root.addView(call)
        setContentView(root)
        refreshBridgeStatus()
    }

    private fun refreshBridgeStatus() {
        statusView.text = SipDialerEngine.statusDetail()
    }

    private fun placeCall(server: String) {
        if (busy) return
        val recipient = numberField.text.toString().trim()
        if (!recipient.matches(Regex("""\+[1-9]\d{7,14}"""))) {
            Toast.makeText(this, "Enter a valid E.164 number", Toast.LENGTH_SHORT).show()
            return
        }
        val token = PhoneSettings.prefs(this).getString("token", null)
        if (token.isNullOrBlank()) {
            Toast.makeText(this, "Pair this phone first", Toast.LENGTH_SHORT).show()
            return
        }
        val simSip = providerSpinner.selectedItemPosition == 0
        val body = JSONObject()
            .put("recipient", recipient)
            .put("provider", if (simSip) "sim_sip" else "handset")
        if (simSip) body.put("agent", "welcome")
        busy = true
        statusView.text = "Queuing call…"
        Thread {
            try {
                val result = PhoneSettings.post(
                    server,
                    "/v1/handset/test-call",
                    body,
                    token,
                    idem = UUID.randomUUID().toString(),
                )
                val jobId = result.optString("id", "")
                runOnUiThread {
                    busy = false
                    statusView.text = "Call queued: $jobId (${result.optString("status", "")})"
                }
            } catch (e: Exception) {
                runOnUiThread {
                    busy = false
                    statusView.text = PhoneSettings.friendlyError(e)
                    Toast.makeText(this, statusView.text, Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }
}