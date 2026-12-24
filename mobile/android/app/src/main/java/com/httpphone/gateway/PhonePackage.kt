package com.httpphone.gateway

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.telephony.SubscriptionManager
import android.telephony.TelephonyManager
import android.util.Base64
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.uimanager.ViewManager
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.security.KeyStore
import java.util.Calendar
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

class PhonePackage : ReactPackage {
    override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> =
        listOf(PhoneModule(context))

    override fun createViewManagers(context: ReactApplicationContext): List<ViewManager<*, *>> = emptyList()
}

class PhoneModule(private val context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
    override fun getName() = "PhoneGateway"

    @ReactMethod
    fun snapshot(promise: Promise) {
        val prefs = PhoneSettings.prefs(context)
        val channels = GatewayStatus.serverChannels(context)
        val sims = if ("sms" in channels || "voice" in channels) PhoneSettings.simCards(context) else emptyList()
        val selected = if (sims.isEmpty()) 0 else PhoneSettings.ensureSelectedSim(context, sims)
        val selectedSim = sims.firstOrNull { it.getInt("slot") == selected } ?: sims.firstOrNull()
        val (activity, smsToday) = TodayStats.get(context, channels)
        val data = Arguments.createMap()
        data.putBoolean("paired", prefs.contains("token"))
        data.putBoolean("running", PhoneService.running)
        data.putBoolean("autostart", prefs.getBoolean("autostart", false))
        data.putString("state", PhoneService.state)
        data.putString("workspace", prefs.getString("workspace", ""))
        data.putString("server", prefs.getString("server", "") ?: "")
        data.putBoolean("emulator", PhoneSettings.isEmulator())
        data.putBoolean("lanHttpAllowed", BuildConfig.DEBUG)
        data.putString("suggestedServer", PhoneSettings.suggestedServer())
        data.putDouble("startedAt", PhoneService.startedAtWall.toDouble())
        data.putDouble("lastSyncAt", PhoneService.lastSyncAt.toDouble())
        data.putDouble("jobsHandled", PhoneService.jobsHandled.get().toDouble())
        data.putBoolean("charging", PhoneSettings.isCharging(context))
        // Home "This phone" card and Settings pairing line. Additive display fields only.
        data.putInt("batteryLevel", batteryLevel(context))
        data.putString("versionName", BuildConfig.VERSION_NAME)
        data.putInt("versionCode", BuildConfig.VERSION_CODE)
        data.putBoolean("releaseBuild", !BuildConfig.DEBUG)
        data.putBoolean("online", PhoneSettings.hasNetwork(context))
        data.putBoolean("batteryUnrestricted", PhoneSettings.isBatteryUnrestricted(context))
        data.putString("deviceName", Build.MODEL)
        data.putString("deviceLabel", PhoneSettings.deviceLabel(context))
        data.putString("networkLabel", PhoneSettings.networkLabel(context))
        data.putInt("selectedSim", selected)
        data.putString("simNumber", selectedSim?.optString("number") ?: "")
        data.putString("simLabel", selectedSim?.optString("label") ?: "Primary SIM")
        data.putBoolean("simReady", selectedSim?.optBoolean("ready") ?: false)
        val simArray = Arguments.createArray()
        for (sim in sims) {
            val row = Arguments.createMap()
            row.putInt("slot", sim.getInt("slot"))
            row.putString("label", sim.optString("label"))
            row.putString("number", sim.optString("number"))
            row.putBoolean("ready", sim.optBoolean("ready"))
            simArray.pushMap(row)
        }
        data.putArray("sims", simArray)
        data.putInt("todayTotal", activity?.optInt("total") ?: 0)
        data.putInt("todayAnswered", activity?.optInt("answered") ?: 0)
        data.putInt("todayUnanswered", activity?.optInt("unanswered") ?: 0)
        data.putInt("todayTalkMinutes", activity?.optInt("talkMinutes") ?: 0)
        data.putInt("todaySmsSent", smsToday?.optInt("sent") ?: 0)
        data.putInt("todaySmsFailed", smsToday?.optInt("failed") ?: 0)
        data.putInt("todaySmsDelivered", smsToday?.optInt("delivered") ?: 0)
        data.putInt("todaySmsInbound", smsToday?.optInt("inbound") ?: 0)
        // Phone setup checklist: one source of truth for the first-run screen, Settings, and Start.
        data.putInt("sdk", Build.VERSION.SDK_INT)
        // WhatsApp through this phone (testing only): installed, and the Accessibility service that presses Send is on.
        if ("whatsapp" in channels) {
            data.putBoolean("whatsappInstalled", WhatsAppAutomation.installed(context))
            data.putBoolean("whatsappAccessOn", WhatsAppAutomation.enabled(context))
            data.putBoolean("whatsappReady", WhatsAppAutomation.ready(context))
            data.putBoolean("whatsappScreenAvailable", WhatsAppAutomation.screenAvailable(context))
        }
        data.putBoolean("setupDone", GatewaySetup.setupDone(context))
        data.putBoolean("smsGranted", GatewaySetup.smsGranted(context))
        data.putBoolean("phoneGranted", GatewaySetup.phoneGranted(context))
        val sipSnap = SipDialerEngine.snapshotJson(context)
        data.putString("sipMode", sipSnap.optString("mode"))
        data.putBoolean("sipConfigured", sipSnap.optBoolean("configured"))
        data.putBoolean("sipRegistered", sipSnap.optBoolean("registered"))
        data.putString("sipCallState", sipSnap.optString("callState"))
        data.putString("sipRemoteParty", sipSnap.optString("remoteParty"))
        data.putBoolean("micGranted", sipSnap.optBoolean("micGranted"))
        if ("voice" in channels) {
            data.putBoolean("voiceBridgeReady", SipDialerEngine.isRegistered())
            data.putBoolean("voiceHelperRunning", false)
            data.putString("bridgeDetail", SipDialerEngine.statusDetail())
        }
        data.putBoolean("notificationsRequired", GatewaySetup.notificationsRequired())
        data.putBoolean("notificationsGranted", GatewaySetup.notificationsGranted(context))
        data.putBoolean("backgroundDataRestricted", GatewaySetup.backgroundDataRestricted(context))
        data.putString("backgroundDataState", GatewaySetup.backgroundDataState(context))
        data.putBoolean("setupRequiredReady", GatewaySetup.requiredReady(context))
        data.putBoolean("setupAllReady", GatewaySetup.allReady(context))
        // Android's own SMS rate limit and the gateway's soft throttle that stays below it.
        if ("sms" in channels) {
            val cap = SmsThrottle.cap(context)
            data.putDouble("smsLimitAt", GatewaySetup.smsLimitAt(context).toDouble())
            data.putBoolean("smsWaitingOnAndroid", SmsFlight.waitingOnAndroid())
            data.putInt("smsCap", cap)
            data.putInt("smsServerCap", SmsThrottle.serverCap(context))
            data.putBoolean("smsOff", SmsThrottle.off(context))
            data.putInt("smsUsed", SmsThrottle.used(context))
            data.putDouble("smsResumeAt", SmsThrottle.resumeAt(context, cap).toDouble())
        }
        val enabledChannels = Arguments.createArray()
        for (name in channels) enabledChannels.pushString(name)
        data.putBoolean("channelsKnown", GatewayStatus.channelsKnown(context))
        data.putArray("channelsEnabled", enabledChannels)
        promise.resolve(data)
    }

    // Battery percentage for the Home card, or -1 when Android cannot report it.
    private fun batteryLevel(context: Context): Int {
        val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return -1
        val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 0)
        return if (level < 0 || scale <= 0) -1 else (level * 100 / scale)
    }

    @ReactMethod
    fun activityPage(kind: String, status: String, query: String, range: String, offset: Int, limit: Int, promise: Promise) {
        Thread {
            try {
                val page = ActivityHistory.page(context, kind, status, query.take(40), range, offset, limit)
                val result = Arguments.createMap()
                val items = Arguments.createArray()
                val source = page.getJSONArray("items")
                for (index in 0 until source.length()) {
                    val item = source.getJSONObject(index)
                    val row = Arguments.createMap()
                    row.putString("id", item.optString("id"))
                    row.putString("kind", item.optString("kind"))
                    row.putString("status", item.optString("status"))
                    row.putString("detail", item.optString("detail"))
                    row.putString("reason", item.optString("reason"))
                    row.putDouble("created", item.optLong("created").toDouble())
                    items.pushMap(row)
                }
                result.putArray("items", items)
                result.putInt("total", page.getInt("total"))
                result.putBoolean("hasMore", page.getBoolean("hasMore"))
                promise.resolve(result)
            } catch (e: Exception) {
                promise.reject("activity", e.message ?: "Could not load history")
            }
        }.start()
    }

    /**
     * The phone's jobs as the gateway (and so the portal) sees them, with the portal's status names. Numbers come back
     * masked and without message text. Rejects when the gateway cannot be reached; the app then shows the local history.
     */
    @ReactMethod
    fun serverActivity(kind: String, status: String, query: String, range: String, offset: Int, limit: Int, promise: Promise) {
        Thread {
            try {
                val address = PhoneSettings.prefs(context).getString("server", null)
                val token = PhoneSettings.token(context)
                check(!address.isNullOrBlank() && !token.isNullOrBlank()) { "Pair this phone first." }
                require(kind == "messages" || kind == "calls" || kind == "whatsapp") { "Unknown activity kind." }
                val body = JSONObject()
                    .put("channel", when (kind) { "calls" -> "voice"; "whatsapp" -> "whatsapp"; else -> "sms" })
                    .put("status", status.takeIf { it != "all" } ?: "")
                    .put("recipient", query.trim().take(16))
                    .put("limit", limit.coerceIn(1, ActivityHistory.MAX_PAGE))
                    .put("offset", offset.coerceAtLeast(0))
                val since = ActivityHistory.sinceMillis(range)
                if (since > 0) body.put("since", since / 1000.0)
                val page = PhoneSettings.post(address, "/v1/handset/activity", body, token)
                val items = Arguments.createArray()
                val source = page.getJSONArray("items")
                for (index in 0 until source.length()) {
                    val item = source.getJSONObject(index)
                    val state = item.optString("status")
                    val row = Arguments.createMap()
                    row.putString("id", item.optString("id"))
                    row.putString("kind", when (item.optString("channel")) { "voice" -> "call"; "whatsapp" -> "whatsapp"; else -> "sms" })
                    row.putString("status", state)
                    row.putString("detail", "To " + item.optString("recipient"))
                    // The gateway's own explanation, shown for the states where the user wants to know why.
                    row.putString("reason", if (state in setOf("failed", "unknown", "cancelled", "expired")) item.optString("detail") else "")
                    row.putDouble("created", item.optDouble("created") * 1000.0)
                    items.pushMap(row)
                }
                val result = Arguments.createMap()
                result.putArray("items", items)
                result.putInt("total", page.optInt("total"))
                result.putBoolean("hasMore", page.optBoolean("hasMore"))
                promise.resolve(result)
            } catch (e: PhoneSettings.AccessDenied) {
                promise.reject("activity", "This phone is no longer paired.")
            } catch (e: Exception) {
                promise.reject("activity", e.message ?: "Could not reach the gateway")
            }
        }.start()
    }

    @ReactMethod
    fun completeSetup(promise: Promise) {
        GatewaySetup.markSetupDone(context)
        promise.resolve(null)
    }

    /**
     * cap > 0 sets the sending limit shared with the website (the gateway stores it, the portal shows it);
     * 0 turns this phone's safety limit off; -1 turns it back on and follows the website.
     */
    @ReactMethod
    fun setSmsCap(cap: Int, promise: Promise) {
        if (cap <= 0) {
            try {
                SmsThrottle.setCap(context, cap)
                promise.resolve(null)
            } catch (e: Exception) {
                promise.reject("sms_cap", e.message ?: "Could not save the SMS limit")
            }
            return
        }
        Thread {
            try {
                require(cap <= SmsThrottle.ANDROID_CEILING) { "The phone can send at most ${SmsThrottle.ANDROID_CEILING} a minute." }
                val address = PhoneSettings.prefs(context).getString("server", null)
                val token = PhoneSettings.token(context)
                check(!address.isNullOrBlank() && !token.isNullOrBlank()) { "Pair this phone first." }
                val saved = PhoneSettings.post(address, "/v1/handset/limit", JSONObject().put("limit_per_minute", cap), token)
                SmsThrottle.setServerCap(context, saved.optInt("sms_per_minute", cap))
                SmsThrottle.setCap(context, -1)
                promise.resolve(null)
            } catch (e: PhoneSettings.AccessDenied) {
                promise.reject("sms_cap", "This phone is no longer paired. Pair it again.")
            } catch (e: Exception) {
                promise.reject("sms_cap", "Could not save the limit on the gateway. ${PhoneSettings.friendlyError(e)}")
            }
        }.start()
    }

    @ReactMethod
    fun enableVoice(promise: Promise) {
        Thread {
            try {
                promise.resolve(VoiceEnable.run(context))
            } catch (e: Exception) {
                promise.reject("enable_voice", e.message ?: "Could not enable voice")
            }
        }.start()
    }

    @ReactMethod
    fun voiceReadiness(promise: Promise) {
        Thread {
            try {
                promise.resolve(VoiceEnable.localReadiness(context))
            } catch (e: Exception) {
                promise.reject("voice_readiness", e.message ?: "Could not read voice status")
            }
        }.start()
    }

    @ReactMethod
    fun openAppVoiceDialer(promise: Promise) {
        try {
            val origin = Uri.parse(PhoneSettings.prefs(context).getString("server", "").orEmpty())
            if (!WorkspaceOrigin.allows(origin)) {
                promise.reject("workspace_origin", "Pair with your workspace server first.")
                return
            }
            context.startActivity(Intent(context, AppVoiceDialerActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("voice_dialer", e.message ?: "Could not open dialer")
        }
    }

    @ReactMethod
    fun runTestLab(promise: Promise) {
        val prefs = PhoneSettings.prefs(context)
        val server = prefs.getString("server", "")?.trim().orEmpty()
        val map = Arguments.createMap()
        map.putString("websiteUrl", server)
        var gatewayOk = false
        if (server.isNotEmpty()) {
            try {
                val connection = URL(server.trimEnd('/') + "/health").openConnection() as HttpURLConnection
                connection.connectTimeout = 4000
                connection.readTimeout = 4000
                gatewayOk = connection.responseCode == 200
                connection.disconnect()
            } catch (_: Exception) {
                gatewayOk = false
            }
        }
        map.putBoolean("gatewayOk", gatewayOk)
        map.putBoolean("paired", prefs.contains("token"))
        map.putBoolean("bridgeCellularReady", SipDialerEngine.isRegistered())
        map.putString("bridgeDetail", SipDialerEngine.statusDetail())
        map.putBoolean("passed", gatewayOk && prefs.contains("token"))
        promise.resolve(map)
    }

    @ReactMethod
    fun bridgeHealth(promise: Promise) {
        try {
            val registered = SipDialerEngine.isRegistered()
            val map = Arguments.createMap()
            map.putBoolean("cellularReady", registered)
            map.putBoolean("audioReady", registered && SipDialerEngine.hasMicPermission(context))
            map.putBoolean("takeover", false)
            map.putString("detail", SipDialerEngine.statusDetail())
            map.putString("privileged", "builtin")
            promise.resolve(map)
        } catch (e: Exception) {
            promise.reject("bridge_health", e.message ?: "Could not read SIP dialer status")
        }
    }

    @ReactMethod
    fun openCallConnectionSettings(kind: String, promise: Promise) {
        try {
            val intent = when (kind) {
                "fallback" -> {
                    val origin = Uri.parse(PhoneSettings.prefs(context).getString("server", "").orEmpty())
                    if (!WorkspaceOrigin.allows(origin)) {
                        promise.reject("workspace_origin", "Pair with your workspace server first.")
                        return
                    }
                    Intent(context, FallbackBridgeDialerActivity::class.java)
                }
                "sip" -> {
                    val origin = Uri.parse(PhoneSettings.prefs(context).getString("server", "").orEmpty())
                    if (!WorkspaceOrigin.allows(origin)) {
                        promise.reject("workspace_origin", "Pair with your workspace server first.")
                        return
                    }
                    // WebRTC SIP belongs on the desktop portal only; phone uses the native test dialer.
                    Intent(context, AppVoiceDialerActivity::class.java)
                }
                "bluetooth" -> Intent(Settings.ACTION_BLUETOOTH_SETTINGS)
                "internet" -> Intent(Settings.ACTION_WIRELESS_SETTINGS)
                else -> {
                    promise.reject("unsupported", "Unknown connection setting")
                    return
                }
            }
            context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            promise.resolve(null)
        } catch (_: android.content.ActivityNotFoundException) {
            promise.reject("settings_unavailable", "Open this connection setting from Android Settings.")
        } catch (_: SecurityException) {
            promise.reject("settings_unavailable", "This phone does not allow opening the connection setting.")
        }
    }

    @ReactMethod
    fun openAppSettings(promise: Promise) {
        try {
            val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                data = Uri.parse("package:${context.packageName}")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("settings", e.message ?: "Open Android Settings > Apps > HTTPPhone manually.")
        }
    }

    @ReactMethod
    fun requestBackgroundData(promise: Promise) {
        try {
            if (!GatewaySetup.backgroundDataRestricted(context)) {
                promise.resolve(true)
                return
            }
            val intent = Intent(Settings.ACTION_IGNORE_BACKGROUND_DATA_RESTRICTIONS_SETTINGS).apply {
                data = Uri.parse("package:${context.packageName}")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
            promise.resolve(false)
        } catch (e: Exception) {
            try {
                context.startActivity(Intent(Settings.ACTION_DATA_USAGE_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                promise.resolve(false)
            } catch (inner: Exception) {
                promise.reject("background_data", inner.message ?: "Open Data Saver settings manually.")
            }
        }
    }

    @ReactMethod
    fun selectSim(slot: Int, promise: Promise) {
        try {
            val available = PhoneSettings.simCards(context).map { it.getInt("slot") }.toSet()
            check(slot in available) { "SIM $slot is not available on this phone." }
            PhoneSettings.prefs(context).edit().putInt("sim_slot", slot).apply()
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sim", e.message ?: "Could not select SIM")
        }
    }

    @ReactMethod
    fun pair(server: String, code: String, requested: ReadableArray?, promise: Promise) {
        Thread {
            try {
                check(!PhoneSettings.prefs(context).contains("token")) { "Reset this phone’s current pairing first." }
                val address = PhoneSettings.address(server)
                val data = JSONObject().put("code", code.trim()).put("name", Build.MODEL.take(70))
                if (requested != null) {
                    val selected = (0 until requested.size()).mapNotNull { requested.getString(it) }.toSet()
                    require(selected.isNotEmpty() && selected.all { it in setOf("sms", "voice", "whatsapp") }) {
                        "Select an available service or use portal settings."
                    }
                    data.put("channels", org.json.JSONArray(selected.toList()))
                }
                val result = PhoneSettings.post(address, "/v1/handset/pair", data)
                PhoneSettings.save(context, address, result.getString("token"), result.getString("workspace"),
                    result.optString("name"), GatewayStatus.parse(result))
                PhoneService.state = "Ready to start"
                promise.resolve(null)
            } catch (_: PhoneSettings.AccessDenied) {
                promise.reject("pair", "That code is invalid, expired or already used. Create a new code in the portal.")
            } catch (e: PhoneSettings.Rejected) {
                val detail = when (e.code) {
                    409 -> "This workspace has reached its phone limit. Remove a phone in the portal before pairing."
                    422 -> "None of the selected services are available for this code. Try a different selection or use portal settings."
                    429 -> "Too many pairing attempts. Wait a few minutes before trying again."
                    else -> "Check the server address and pairing code. Server returned HTTP ${e.code}."
                }
                promise.reject("pair", detail)
            } catch (e: Exception) {
                promise.reject("pair", PhoneSettings.friendlyError(e))
            }
        }.start()
    }

    @ReactMethod
    fun connectAndStart(server: String, code: String, promise: Promise) {
        Thread {
            try {
                val prefs = PhoneSettings.prefs(context)
                if (!prefs.contains("token")) {
                    val trimmed = code.trim()
                    check(trimmed.length in listOf(6, 8)) { "Enter the 6- or 8-digit code from the portal." }
                    check(server.isNotBlank()) { "Enter the portal address from Phones." }
                    val address = PhoneSettings.address(server)
                    val data = JSONObject().put("code", trimmed).put("name", Build.MODEL.take(70))
                    val result = PhoneSettings.post(address, "/v1/handset/pair", data)
                    PhoneSettings.save(
                        context, address, result.getString("token"), result.getString("workspace"),
                        result.optString("name"), GatewayStatus.parse(result),
                    )
                    PhoneService.state = "Ready to start"
                }
                context.runOnUiQueueThread {
                    try {
                        PhoneSettings.requireGatewayNotificationPermission(context)
                        check(PhoneSettings.prefs(context).edit().putBoolean("autostart", true).commit()) {
                            "Could not save gateway startup setting."
                        }
                        PhoneSettings.startGatewayService(context)
                        promise.resolve(null)
                    } catch (e: Exception) {
                        promise.reject("connect", e.message ?: "Could not start the gateway")
                    }
                }
            } catch (_: PhoneSettings.AccessDenied) {
                promise.reject("connect", "Invalid or expired pairing code. Create a new code in the portal.")
            } catch (e: PhoneSettings.Rejected) {
                promise.reject("connect", "Portal returned HTTP ${e.code}. Check the URL and code.")
            } catch (e: Exception) {
                promise.reject("connect", PhoneSettings.friendlyError(e))
            }
        }.start()
    }

    @ReactMethod
    fun start(promise: Promise) {
        try {
            val prefs = PhoneSettings.prefs(context)
            check(prefs.contains("token")) { "Pair a workspace first." }
            PhoneSettings.requireGatewayNotificationPermission(context)
            val previouslyEnabled = prefs.getBoolean("autostart", false)
            check(prefs.edit().putBoolean("autostart", true).commit()) { "Could not save gateway startup setting." }
            try {
                PhoneSettings.startGatewayService(context)
            } catch (error: RuntimeException) {
                prefs.edit().putBoolean("autostart", previouslyEnabled).commit()
                throw error
            }
            promise.resolve(null)
        } catch (error: Exception) {
            promise.reject("start", error.message ?: "Could not start gateway")
        }
    }

    @ReactMethod
    fun stop(promise: Promise) {
        try {
            SipDialerEngine.stop()
            PhoneSettings.stopGatewayService(context)
            promise.resolve(null)
        } catch (error: Exception) {
            promise.reject("stop", error.message ?: "Could not stop gateway")
        }
    }

    /** Restart after reboot, on or off, without starting or stopping the gateway now. */
    @ReactMethod
    fun setAutostart(enabled: Boolean, promise: Promise) {
        try {
            check(PhoneSettings.prefs(context).edit().putBoolean("autostart", enabled).commit()) { "Could not save the restart setting." }
            promise.resolve(null)
        } catch (error: Exception) {
            promise.reject("autostart", error.message ?: "Could not save the restart setting")
        }
    }

    /** The phones paired to this phone's workspace (names and online state), so the Bridge screen can show them. */
    @ReactMethod
    fun workspacePhones(promise: Promise) {
        Thread {
            try {
                val server = PhoneSettings.prefs(context).getString("server", null)
                val token = PhoneSettings.token(context)
                require(server != null) { "This phone is not paired." }
                val roster = PhoneSettings.post(server, "/v1/handset/phones", JSONObject(), token)
                if (token != null && !PhoneService.running) PhoneSettings.acceptGatewayChannels(context, token, GatewayStatus.parse(roster))
                roster.optInt("sms_per_minute", 0).takeIf { it > 0 }?.let { SmsThrottle.setServerCap(context, it) }
                val phones = Arguments.createArray()
                val source = roster.getJSONArray("phones")
                for (index in 0 until source.length()) {
                    val item = source.getJSONObject(index)
                    val row = Arguments.createMap()
                    row.putString("name", item.optString("name"))
                    row.putBoolean("online", item.optBoolean("online"))
                    row.putBoolean("self", item.optBoolean("this"))
                    phones.pushMap(row)
                }
                val result = Arguments.createMap()
                result.putArray("phones", phones)
                result.putInt("maxPhones", roster.optInt("max_phones"))
                result.putInt("smsPerMinute", roster.optInt("sms_per_minute"))
                promise.resolve(result)
            } catch (e: PhoneSettings.AccessDenied) {
                promise.reject("phones", "This phone is no longer paired.")
            } catch (e: Exception) {
                promise.reject("phones", e.message ?: "Could not reach the gateway")
            }
        }.start()
    }

    @ReactMethod
    fun forget(promise: Promise) {
        try {
            PhoneSettings.stopGatewayService(context)
        } catch (error: Exception) {
            promise.reject("forget", error.message ?: "Could not stop gateway before resetting pairing")
            return
        }
        Thread {
            // Tell the gateway this phone is gone so the portal stops listing it. If the network is down the
            // reset still completes, and the owner can remove the phone from the portal later.
            val server = PhoneSettings.prefs(context).getString("server", null)
            val token = try { PhoneSettings.token(context) } catch (_: Exception) { null }
            if (server != null && token != null) {
                try {
                    PhoneSettings.post(server, "/v1/handset/unpair", JSONObject(), token)
                } catch (_: Exception) {
                }
            }
            PhoneSettings.clear(context)
            promise.resolve(null)
        }.start()
    }

    @ReactMethod
    fun requestBatteryUnrestricted(promise: Promise) {
        try {
            if (PhoneSettings.isBatteryUnrestricted(context)) {
                promise.resolve(true)
                return
            }
            val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                data = Uri.parse("package:${context.packageName}")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
            promise.resolve(false)
        } catch (e: Exception) {
            try {
                val fallback = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                context.startActivity(fallback)
                promise.resolve(false)
            } catch (inner: Exception) {
                promise.reject("battery", inner.message ?: "Open battery settings manually.")
            }
        }
    }

    /** Opens Android's Accessibility settings, where the user turns on "HTTPPhone WhatsApp automation". */
    @ReactMethod
    fun openWhatsAppAccessibility(promise: Promise) {
        try {
            context.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("whatsapp", e.message ?: "Could not open Accessibility settings")
        }
    }



    @ReactMethod
    fun sipStatus(promise: Promise) {
        try {
            val s = SipDialerEngine.snapshotJson(context)
            val map = Arguments.createMap()
            map.putString("mode", s.optString("mode"))
            map.putBoolean("configured", s.optBoolean("configured"))
            map.putBoolean("registered", s.optBoolean("registered"))
            map.putString("detail", s.optString("detail"))
            map.putString("server", s.optString("server"))
            map.putInt("port", s.optInt("port", 5060))
            map.putString("username", s.optString("username"))
            map.putString("domain", s.optString("domain"))
            map.putBoolean("manualOverride", s.optBoolean("manualOverride"))
            map.putBoolean("autoAnswer", s.optBoolean("autoAnswer"))
            map.putString("callState", s.optString("callState"))
            map.putString("callDirection", s.optString("callDirection"))
            map.putString("remoteParty", s.optString("remoteParty"))
            map.putDouble("callStartedAt", s.optLong("callStartedAt").toDouble())
            map.putBoolean("muted", s.optBoolean("muted"))
            map.putBoolean("speaker", s.optBoolean("speaker"))
            map.putBoolean("micGranted", s.optBoolean("micGranted"))
            map.putString("lastError", s.optString("lastError"))
            promise.resolve(map)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not read SIP dialer status")
        }
    }

    @ReactMethod
    fun sipConfigure(server: String, port: Int, username: String, password: String, domain: String, promise: Promise) {
        try {
            SipDialerEngine.configureManual(context, server, port, username, password, domain)
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Invalid SIP settings")
        }
    }

    @ReactMethod
    fun sipClearManual(promise: Promise) {
        try {
            SipDialerEngine.clearManualOverride(context)
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not reset SIP settings")
        }
    }

    @ReactMethod
    fun sipConnect(promise: Promise) {
        try {
            SipDialerEngine.ensureStarted(context, forceRestart = true)
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not connect SIP dialer")
        }
    }

    @ReactMethod
    fun sipDisconnect(promise: Promise) {
        try {
            SipDialerEngine.stop()
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not disconnect SIP dialer")
        }
    }

    @ReactMethod
    fun sipDial(target: String, promise: Promise) {
        try {
            SipDialerEngine.dial(context, target)
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not place SIP call")
        }
    }

    @ReactMethod
    fun sipAnswer(promise: Promise) {
        try {
            SipDialerEngine.answer(context)
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not answer SIP call")
        }
    }

    @ReactMethod
    fun sipHangup(promise: Promise) {
        try {
            SipDialerEngine.hangup()
            promise.resolve(null)
        } catch (e: Exception) {
            promise.reject("sip", e.message ?: "Could not end SIP call")
        }
    }

    @ReactMethod
    fun sipSetMuted(muted: Boolean, promise: Promise) {
        SipDialerEngine.setMuted(muted)
        promise.resolve(null)
    }

    @ReactMethod
    fun sipSetSpeaker(speaker: Boolean, promise: Promise) {
        SipDialerEngine.setSpeaker(context, speaker)
        promise.resolve(null)
    }

    @ReactMethod
    fun sipSendDtmf(digit: String, promise: Promise) {
        digit.firstOrNull()?.let { SipDialerEngine.sendDtmf(it) }
        promise.resolve(null)
    }

    @ReactMethod
    fun sipSetAutoAnswer(enabled: Boolean, promise: Promise) {
        SipDialerEngine.setAutoAnswer(context, enabled)
        promise.resolve(null)
    }

    /** Legacy no-op: the built-in SIP dialer is the only mode. */
    @ReactMethod
    fun sipSetMode(mode: String, promise: Promise) {
        val next = SipDialerConfig.normalizeMode(mode)
        promise.resolve(next)
    }

    @ReactMethod
    fun sipTestCall(recipient: String, agent: String, promise: Promise) {
        Thread {
            try {
                val server = PhoneSettings.prefs(context).getString("server", null)
                val token = PhoneSettings.token(context)
                check(!server.isNullOrBlank() && !token.isNullOrBlank()) { "Pair this phone first." }
                val clean = recipient.trim()
                require(clean.matches(Regex("""\+[1-9]\d{7,14}"""))) {
                    "Enter an allowlisted E.164 test number (e.g. +14155550100) for API Echo Test."
                }
                val body = JSONObject()
                    .put("recipient", clean)
                    .put("provider", "sim_sip")
                    .put("agent", agent.ifBlank { "echo" })
                val res = PhoneSettings.post(server, "/v1/handset/test-call", body, token)
                promise.resolve(res.optString("id", "queued"))
            } catch (e: PhoneSettings.Rejected) {
                promise.reject("sip_test", e.message?.takeIf { it.isNotBlank() } ?: ("Gateway returned HTTP " + e.code))
            } catch (e: Exception) {
                promise.reject("sip_test", e.message ?: "Could not queue API test call")
            }
        }.start()
    }
}

object PhoneSettings {
    private const val ALIAS = "httpphone-handset"
    private val privateHost = Regex(
        "^(localhost|127[.]0[.]0[.]1|10[.]0[.]2[.]2|10[.]\\d{1,3}[.]\\d{1,3}[.]\\d{1,3}|192[.]168[.]\\d{1,3}[.]\\d{1,3}|172[.](1[6-9]|2\\d|3[01])[.]\\d{1,3}[.]\\d{1,3})$"
    )

    fun prefs(context: Context) = context.getSharedPreferences("gateway", Context.MODE_PRIVATE)

    fun isBatteryUnrestricted(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < 23) return true
        val power = context.getSystemService(PowerManager::class.java) ?: return true
        return power.isIgnoringBatteryOptimizations(context.packageName)
    }

    fun shouldRunGateway(context: Context): Boolean =
        prefs(context).let { it.getBoolean("autostart", false) && it.contains("token") }

    fun startGatewayService(context: Context) {
        val service = Intent(context, PhoneService::class.java)
        if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(service)
        else context.startService(service)
    }

    fun stopGatewayService(context: Context) {
        check(prefs(context).edit().putBoolean("autostart", false).commit()) { "Could not save gateway stop setting." }
        context.stopService(Intent(context, PhoneService::class.java))
    }

    fun requireGatewayNotificationPermission(context: Context) {
        check(GatewaySetup.notificationsGranted(context)) { "Allow notifications before starting the gateway." }
    }

    fun hasNetwork(context: Context): Boolean {
        val connectivity = context.getSystemService(ConnectivityManager::class.java) ?: return true
        val network = connectivity.activeNetwork ?: return false
        val caps = connectivity.getNetworkCapabilities(network) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    fun isCharging(context: Context): Boolean {
        val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return false
        val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        return status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
    }

    fun deviceLabel(context: Context): String {
        val custom = prefs(context).getString("device_label", null)?.trim().orEmpty()
        if (custom.isNotEmpty()) return custom
        return if (isEmulator()) "Android 01" else Build.MODEL.take(24).ifBlank { "Android phone" }
    }

    fun networkLabel(context: Context): String {
        val connectivity = context.getSystemService(ConnectivityManager::class.java)
        val network = connectivity?.activeNetwork
        val caps = network?.let { connectivity.getNetworkCapabilities(it) }
        if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true) return "Wi‑Fi"
        if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true) {
            if (context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) {
                return "Mobile data"
            }
            val telephony = context.getSystemService(TelephonyManager::class.java) ?: return "Mobile data"
            return when (telephony.dataNetworkType) {
                TelephonyManager.NETWORK_TYPE_NR -> "5G"
                TelephonyManager.NETWORK_TYPE_LTE -> "4G VoLTE"
                TelephonyManager.NETWORK_TYPE_HSPAP,
                TelephonyManager.NETWORK_TYPE_HSPA,
                TelephonyManager.NETWORK_TYPE_UMTS -> "3G"
                TelephonyManager.NETWORK_TYPE_EDGE,
                TelephonyManager.NETWORK_TYPE_GPRS -> "2G"
                else -> "Mobile data"
            }
        }
        return if (hasNetwork(context)) "Online" else "Offline"
    }

    fun simCards(context: Context): List<JSONObject> {
        val list = mutableListOf<JSONObject>()
        if (context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) {
            return listOf(
                JSONObject().put("slot", 1).put("label", "Primary SIM").put("number", "SIM not readable").put("ready", false)
            )
        }
        val subscriptions = context.getSystemService(SubscriptionManager::class.java)
        val active = try {
            subscriptions?.activeSubscriptionInfoList
        } catch (_: SecurityException) {
            null
        }
        if (active.isNullOrEmpty()) {
            return listOf(
                JSONObject().put("slot", 1).put("label", "Primary SIM")
                    .put("number", if (isEmulator()) "+91 XXXXX XXXXX" else "No SIM detected")
                    .put("ready", isEmulator())
            )
        }
        for (info in active) {
            val slot = info.simSlotIndex + 1
            val number = info.number?.trim().orEmpty().ifBlank {
                if (isEmulator()) "+91 XXXXX XXXXX" else "Number hidden"
            }
            val label = when (slot) {
                1 -> "Primary SIM"
                2 -> "Secondary SIM"
                else -> "SIM $slot"
            }
            list += JSONObject()
                .put("slot", slot)
                .put("label", label)
                .put("number", maskNumber(number))
                .put("ready", info.carrierName?.isNotBlank() == true || number.isNotBlank())
        }
        return list.sortedBy { it.getInt("slot") }
    }

    private fun maskNumber(raw: String): String {
        if (isEmulator()) return "+91 XXXXX XXXXX"
        return maskContact(raw)
    }

    /** Same masking as the SIM card number, but never replaced by a placeholder (used for message and call history). */
    fun maskContact(raw: String): String {
        val digits = raw.filter { it.isDigit() || it == '+' }
        if (digits.length < 8) return raw.ifBlank { "Number hidden" }
        if (digits.startsWith("+") && digits.length >= 10) {
            val cc = if (digits.startsWith("+91")) "+91" else digits.take(3)
            return "$cc XXXXX ${digits.takeLast(5)}"
        }
        return digits.take(2) + " XXXXX " + digits.takeLast(2)
    }

    private fun dayStart(): Long = Calendar.getInstance().apply {
        set(Calendar.HOUR_OF_DAY, 0)
        set(Calendar.MINUTE, 0)
        set(Calendar.SECOND, 0)
        set(Calendar.MILLISECOND, 0)
    }.timeInMillis

    fun ensureSelectedSim(context: Context, sims: List<JSONObject>): Int {
        val prefs = prefs(context)
        val available = sims.map { it.getInt("slot") }
        val fallback = available.firstOrNull() ?: 1
        val current = prefs.getInt("sim_slot", 0)
        if (current in available) return current
        prefs.edit().putInt("sim_slot", fallback).apply()
        return fallback
    }

    fun todayActivity(context: Context): JSONObject {
        // Gateway-only voice jobs for the companion dashboard (not the whole device call log).
        val start = dayStart()
        var total = 0
        var answered = 0
        var unanswered = 0
        val prefs = prefs(context)
        for ((key, value) in prefs.all) {
            if (!key.startsWith("job_") || value !is String) continue
            val entry = try {
                JSONObject(value)
            } catch (_: Exception) {
                continue
            }
            if (entry.optLong("created") < start) continue
            if (!entry.has("status") || entry.isSmsEntry()) continue
            total += 1
            when (entry.optString("status")) {
                "answered", "completed" -> answered += 1
                else -> unanswered += 1
            }
        }
        return JSONObject()
            .put("total", total)
            .put("answered", answered)
            .put("unanswered", unanswered)
            .put("talkMinutes", 0)
    }

    fun todaySms(context: Context): JSONObject {
        val start = dayStart()
        var sent = 0
        var failed = 0
        var delivered = 0
        var inbound = 0
        val prefs = prefs(context)
        for ((key, value) in prefs.all) {
            if (value !is String) continue
            if (key.startsWith("job_")) {
                val entry = try {
                    JSONObject(value)
                } catch (_: Exception) {
                    continue
                }
                if (entry.optLong("created") < start || !entry.isSmsEntry()) continue
                when (entry.optString("status")) {
                    "delivered" -> delivered += 1
                    "sent" -> sent += 1
                    "failed" -> failed += 1
                }
            } else if (key.startsWith("in_")) {
                val entry = try {
                    JSONObject(value)
                } catch (_: Exception) {
                    continue
                }
                if (entry.optLong("created") >= start && entry.optBoolean("reported")) inbound += 1
            }
        }
        return JSONObject()
            .put("sent", sent + delivered)
            .put("failed", failed)
            .put("delivered", delivered)
            .put("inbound", inbound)
    }

    fun recentTraffic(context: Context): List<JSONObject> {
        val prefs = prefs(context)
        val start = dayStart()
        val items = mutableListOf<JSONObject>()
        for ((key, value) in prefs.all) {
            if (value !is String) continue
            try {
                when {
                    key.startsWith("job_") -> {
                        val entry = JSONObject(value)
                        if (entry.optLong("created") < start) continue
                        val kind = if (entry.has("n")) "sms" else "call"
                        items += JSONObject()
                            .put("id", key.removePrefix("job_"))
                            .put("kind", kind)
                            .put("status", entry.optString("status").ifBlank { "pending" })
                            .put("detail", if (kind == "sms") "Outbound SMS" else "Outbound call")
                            .put("created", entry.optLong("created"))
                    }
                    key.startsWith("in_") -> {
                        val entry = JSONObject(value)
                        if (entry.optLong("created") < start) continue
                        items += JSONObject()
                            .put("id", entry.optString("id", key.removePrefix("in_")))
                            .put("kind", "inbound")
                            .put("status", if (entry.optBoolean("reported")) "forwarded" else "queued")
                            .put("detail", entry.optString("sender").ifBlank { "Inbound SMS" })
                            .put("created", entry.optLong("created"))
                    }
                }
            } catch (_: Exception) {
            }
        }
        return items.sortedByDescending { it.optLong("created") }.take(20)
    }

    fun isEmulator(): Boolean {
        val product = Build.PRODUCT.lowercase()
        val model = Build.MODEL.lowercase()
        val hardware = Build.HARDWARE.lowercase()
        val fingerprint = Build.FINGERPRINT.lowercase()
        return fingerprint.startsWith("generic")
            || fingerprint.contains("emulator")
            || model.contains("emulator")
            || model.contains("android sdk")
            || model.contains("sdk_gphone")
            || product.contains("sdk")
            || product.contains("emulator")
            || hardware.contains("goldfish")
            || hardware.contains("ranchu")
    }

    fun suggestedServer(): String =
        if (BuildConfig.DEBUG && isEmulator()) "http://10.0.2.2:8000" else ""

    fun address(raw: String): String {
        var text = raw.trim().trimEnd('/')
        if (BuildConfig.DEBUG && isEmulator()) {
            text = text
                .replace("://127.0.0.1", "://10.0.2.2", ignoreCase = false)
                .replace("://localhost", "://10.0.2.2", ignoreCase = true)
        }
        val uri = URI(text)
        val host = uri.host ?: throw IllegalArgumentException("Enter a valid server address.")
        require(uri.userInfo == null && uri.query == null && uri.fragment == null && uri.path.isEmpty()) {
            "Use a server origin without a path."
        }
        if (host == "127.0.0.1" || host.equals("localhost", ignoreCase = true)) {
            throw IllegalArgumentException(
                if (isEmulator()) "Use http://10.0.2.2:8000 on the Android emulator (127.0.0.1 is the emulator itself)."
                else "This phone cannot reach 127.0.0.1 on your Mac. Start the server with --lan YOUR_MAC_IP and enter http://YOUR_MAC_IP:8000."
            )
        }
        require(uri.scheme == "https" || (BuildConfig.DEBUG && uri.scheme == "http" && privateHost.matches(host))) {
            if (uri.scheme == "http" && privateHost.matches(host) && !BuildConfig.DEBUG) {
                "This APK requires HTTPS. For the Mac’s Wi-Fi HTTP address, use Download Wi-Fi test APK in the portal."
            } else {
                "Use an HTTPS server address. The Wi-Fi test APK allows HTTP only on private networks."
            }
        }
        return uri.toASCIIString()
    }

    fun friendlyError(error: Exception): String {
        val detail = error.message ?: error.javaClass.simpleName
        if (detail.contains("Failed to connect", ignoreCase = true)
            || detail.contains("ECONNREFUSED", ignoreCase = true)
            || detail.contains("ENETUNREACH", ignoreCase = true)
            || detail.contains("ConnectException", ignoreCase = true)
        ) {
            return if (isEmulator()) {
                "Cannot reach the Mac gateway. Use http://10.0.2.2:8000 while Uvicorn is running on port 8000."
            } else {
                "Cannot reach the gateway. Use your Mac Wi-Fi IP (http://192.168.x.x:8000) and start with scripts/run_local.py --lan THAT_IP."
            }
        }
        return detail
    }

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        return generator.generateKey()
    }

    @Synchronized
    fun save(context: Context, address: String, token: String, workspace: String, label: String, channels: Set<String>?) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val locked = Base64.encodeToString(cipher.iv + cipher.doFinal(token.toByteArray()), Base64.NO_WRAP)
        GatewayStatus.clearLegacy(context)
        val change = prefs(context).edit().clear().putString("server", address).putString("workspace", workspace)
            .putString("token", locked).putString("device_label", label)
        if (channels != null) change.putString(GatewayStatus.KEY, channels.joinToString(","))
        check(change.commit()) { "Could not save pairing." }
    }

    @Synchronized
    fun token(context: Context): String? {
        val entry = prefs(context).getString("token", null) ?: return null
        val bytes = Base64.decode(entry, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
        return cipher.doFinal(bytes.copyOfRange(12, bytes.size)).toString(Charsets.UTF_8)
    }

    @Synchronized
    fun acceptGatewayChannels(context: Context, connectionToken: String, channels: Set<String>?) {
        if (channels == null || token(context) != connectionToken) return
        val encoded = channels.joinToString(",")
        val prefs = prefs(context)
        if (prefs.getString(GatewayStatus.KEY, null) != encoded) {
            prefs.edit().putString(GatewayStatus.KEY, encoded).apply()
            if ("sms" !in channels) InboundJournal.discardPending(context)
        }
    }

    @Synchronized
    fun clear(context: Context) {
        GatewayStatus.clearLegacy(context)
        prefs(context).edit().clear().commit()
    }

    class AccessDenied : Exception("Phone is no longer paired")

    /** The gateway understood the request and refused it (4xx other than 401). Retrying the same request cannot help. */
    class Rejected(val code: Int) : IllegalStateException("Server returned HTTP $code.") {
        /** Worth sending again later: the gateway is busy or rate limiting, not refusing this report. */
        val transient get() = code == 408 || code == 425 || code == 429
    }

    fun get(server: String, path: String, token: String? = null, readTimeoutMs: Int = 5000): JSONObject {
        val base = server.trimEnd('/')
        val connection = URL("$base$path").openConnection() as HttpURLConnection
        try {
            connection.requestMethod = "GET"
            connection.connectTimeout = 5000
            connection.readTimeout = readTimeoutMs
            if (token != null) connection.setRequestProperty("Authorization", "Bearer $token")
            val code = connection.responseCode
            if (code == 401) throw AccessDenied()
            check(code in 200..299) { "Server returned HTTP $code." }
            return connection.inputStream.bufferedReader().use { JSONObject(it.readText()) }
        } catch (error: Throwable) {
            // Only failed exchanges drop the socket; successful ones keep the connection alive for the next poll.
            connection.disconnect()
            throw error
        }
    }

    fun post(server: String, path: String, data: JSONObject, token: String? = null,
             readTimeoutMs: Int = 5000, idem: String? = null): JSONObject {
        val connection = URL(server + path).openConnection() as HttpURLConnection
        try {
            connection.instanceFollowRedirects = false
            connection.requestMethod = "POST"
            connection.connectTimeout = 5000
            connection.readTimeout = readTimeoutMs
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            if (!idem.isNullOrBlank()) connection.setRequestProperty("Idempotency-Key", idem)
            if (token != null) connection.setRequestProperty("Authorization", "Bearer $token")
            connection.outputStream.use { it.write(data.toString().toByteArray(Charsets.UTF_8)) }
            val code = connection.responseCode
            if (code == 401) throw AccessDenied()
            if (code == 404 && path.contains("/result")) return JSONObject()
            if (code in 400..499) throw Rejected(code)
            check(code in 200..299) { "Server returned HTTP $code." }
            if (code == 204) return JSONObject()
            return connection.inputStream.bufferedReader().use { JSONObject(it.readText()) }
        } catch (error: Rejected) {
            // Drain the unread 4xx body so the pooled keep-alive connection stays reusable.
            drainQuietly(connection)
            throw error
        } catch (error: Throwable) {
            connection.disconnect()
            throw error
        }
    }

    /** Reads and closes an error body so HttpURLConnection can reuse the underlying keep-alive connection. */
    private fun drainQuietly(connection: HttpURLConnection) {
        try {
            connection.errorStream?.use { stream ->
                val sink = ByteArray(4096)
                while (stream.read(sink) != -1) { }
            }
        } catch (_: Exception) {
            connection.disconnect()
        }
    }
}
