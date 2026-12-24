package com.httpphone.gateway

import android.content.Context
import androidx.core.content.ContextCompat
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.WritableMap
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** One entry: start the gateway, pull SIP provisioning, and report built-in SIP dialer readiness. */
object VoiceEnable {
    fun run(context: Context, startGateway: Boolean = true): WritableMap {
        val app = context.applicationContext
        if (startGateway && PhoneSettings.shouldRunGateway(app) && !PhoneService.running) {
            ContextCompat.startForegroundService(app, android.content.Intent(app, PhoneService::class.java))
            Thread.sleep(400)
        }
        applySipFromPull(app)
        SipDialerEngine.ensureStarted(app)
        val body = mergeLocalAndServer(app)
        return body
    }

    private fun applySipFromPull(app: Context) {
        val prefs = PhoneSettings.prefs(app)
        val address = prefs.getString("server", "").orEmpty().trim()
        val token = PhoneSettings.token(app)
        if (address.isBlank() || token.isNullOrBlank()) return
        runCatching {
            val body = JSONObject().put("channels", org.json.JSONArray().put("voice"))
                .put("bridge_cellular_ready", SipDialerEngine.isRegistered())
                .put("bridge_detail", SipDialerEngine.statusDetail().take(240))
            val response = PhoneSettings.post(address, "/v1/handset/pull", body, token, readTimeoutMs = 8000)
            SimSipBridgeSync.maybeApply(app, response)
        }
    }

    fun localReadiness(context: Context): WritableMap = mergeLocalAndServer(context.applicationContext)

    private fun mergeLocalAndServer(app: Context): WritableMap {
        val map = Arguments.createMap()
        val checks = Arguments.createArray()
        var ready = true
        fun add(id: String, label: String, ok: Boolean, detail: String, required: Boolean = true) {
            val c = Arguments.createMap()
            c.putString("id", id)
            c.putString("label", label)
            c.putBoolean("ok", ok)
            c.putString("detail", detail)
            c.putBoolean("required", required)
            checks.pushMap(c)
            if (required && !ok) ready = false
        }
        add(
            "microphone",
            "Microphone permission",
            SipDialerEngine.hasMicPermission(app),
            if (SipDialerEngine.hasMicPermission(app)) "" else "Allow the microphone in the Dialer tab.",
        )
        val gatewayRequired = PhoneSettings.shouldRunGateway(app)
        add(
            "gateway_running",
            "Gateway service",
            PhoneService.running || !gatewayRequired,
            if (PhoneService.running || !gatewayRequired) "" else "Tap Start gateway.",
            required = gatewayRequired,
        )
        val registered = SipDialerEngine.isRegistered()
        add("sip_registration", "SIP to server", registered, SipDialerEngine.statusDetail())
        val seen = mutableSetOf("microphone", "gateway_running", "sip_registration")
        fetchServerReadiness(app)?.let { server ->
            for (i in 0 until server.length()) {
                val row = server.getJSONObject(i)
                val id = row.getString("id")
                if (id in seen) continue
                seen.add(id)
                add(id, row.getString("label"), row.getBoolean("ok"), row.optString("detail", ""))
            }
        }
        map.putArray("checks", checks)
        map.putBoolean("ready", ready)
        return map
    }

    private fun fetchServerReadiness(app: Context): org.json.JSONArray? {
        val address = PhoneSettings.prefs(app).getString("server", "").orEmpty().trim()
        val token = PhoneSettings.token(app)
        if (address.isBlank() || token.isNullOrBlank()) return null
        return runCatching {
            val latch = CountDownLatch(1)
            val ref = AtomicReference<JSONObject?>(null)
            Thread {
                ref.set(runCatching {
                    PhoneSettings.get(address, "/v1/handset/voice-readiness", token)
                }.getOrNull())
                latch.countDown()
            }.start()
            latch.await(6, TimeUnit.SECONDS)
            ref.get()?.optJSONArray("checks")
        }.getOrNull()
    }
}
