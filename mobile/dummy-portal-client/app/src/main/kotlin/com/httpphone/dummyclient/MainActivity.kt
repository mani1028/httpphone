package com.httpphone.dummyclient

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.Button
import android.widget.EditText
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import kotlin.concurrent.thread

/**
 * Minimal "external app" for dev: talks to the same HTTPPhone gateway/portal API as your backend would.
 * Does not replace the SIM bridge on the phone — it only verifies routing from a second APK to the server.
 */
class MainActivity : AppCompatActivity() {
    private lateinit var server: EditText
    private lateinit var apiKey: EditText
    private lateinit var recipient: EditText
    private lateinit var log: TextView

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val prefs = getSharedPreferences("dummy", MODE_PRIVATE)
        server = EditText(this).apply {
            hint = "Gateway URL (http://192.168.x.x:8000)"
            setText(prefs.getString("server", ""))
        }
        apiKey = EditText(this).apply {
            hint = "Dispatch API key (Bearer)"
            setText(prefs.getString("key", ""))
        }
        recipient = EditText(this).apply {
            hint = "E.164 test number"
            setText(prefs.getString("recipient", ""))
        }
        log = TextView(this).apply { text = "Ready.\n" }
        val check = Button(this).apply { text = "GET /v1/sim-bridge" }
        val call = Button(this).apply { text = "POST dev voice (sim_sip echo)" }
        val portal = Button(this).apply { text = "Open portal in browser" }
        check.setOnClickListener { runRequest("GET", "/v1/sim-bridge", null) }
        call.setOnClickListener {
            val body = """{"provider":"sim_sip","recipient":"${recipient.text}","agent":"echo","ttl":120}"""
            runRequest("POST", "/v1/calls", body)
        }
        portal.setOnClickListener {
            val base = server.text.toString().trimEnd('/')
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(base)))
        }
        val column = android.widget.LinearLayout(this).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            setPadding(32, 32, 32, 32)
            addView(server)
            addView(apiKey)
            addView(recipient)
            addView(check)
            addView(call)
            addView(portal)
            addView(ScrollView(context).apply { addView(log) })
        }
        setContentView(column)
        handleDeepLink(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleDeepLink(intent)
    }

    private fun handleDeepLink(intent: Intent?) {
        val uri = intent?.data ?: return
        if (uri.scheme != "httpphone-dev" || uri.host != "gateway") return
        uri.getQueryParameter("server")?.let { server.setText(it) }
        when (uri.path?.trim('/')) {
            "check" -> runRequest("GET", "/v1/sim-bridge", null)
            "call" -> {
                uri.getQueryParameter("recipient")?.let { recipient.setText(it) }
                val body = """{"provider":"sim_sip","recipient":"${recipient.text}","agent":"echo","ttl":120}"""
                runRequest("POST", "/v1/calls", body)
            }
        }
    }

    private fun runRequest(method: String, path: String, jsonBody: String?) {
        val base = server.text.toString().trimEnd('/')
        val key = apiKey.text.toString().trim()
        if (base.isBlank() || key.isBlank()) {
            append("Set server URL and API key.\n")
            return
        }
        getSharedPreferences("dummy", MODE_PRIVATE).edit()
            .putString("server", base)
            .putString("key", key)
            .putString("recipient", recipient.text.toString())
            .apply()
        append("$method $path …\n")
        thread {
            try {
                val url = URL(base + path)
                val conn = (url.openConnection() as HttpURLConnection).apply {
                    requestMethod = method
                    connectTimeout = 8000
                    readTimeout = 15000
                    setRequestProperty("Authorization", "Bearer $key")
                    if (jsonBody != null) {
                        setRequestProperty("Content-Type", "application/json")
                        setRequestProperty("Idempotency-Key", "dummy-" + UUID.randomUUID())
                        doOutput = true
                        outputStream.use { it.write(jsonBody.toByteArray()) }
                    }
                }
                val code = conn.responseCode
                val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
                    ?.bufferedReader()?.readText().orEmpty()
                runOnUiThread { append("HTTP $code\n$text\n\n") }
            } catch (e: Exception) {
                runOnUiThread { append("Error: ${e.message}\n\n") }
            }
        }
    }

    private fun append(line: String) {
        log.append(line)
    }
}