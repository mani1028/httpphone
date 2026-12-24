package com.httpphone.gateway

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.telecom.TelecomManager
import android.telephony.PhoneStateListener
import android.telephony.SmsManager
import android.telephony.SubscriptionManager
import android.telephony.TelephonyManager
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Android rejects SMS with RESULT_ERROR_LIMIT_EXCEEDED once its radio queue holds a handful of unsent messages,
 * so the gateway only pulls more SMS jobs while few parts are still waiting for their "sent" callback.
 */
object SmsFlight {
    private const val DEFAULT_PARTS_IN_FLIGHT = 4
    private const val FULL_LIMIT_PARTS_IN_FLIGHT = 8
    // Long enough to outlast Android's own "allow many SMS?" prompt, so queued jobs do not pile up behind it.
    private const val STALE_MS = 90_000L
    private const val OS_PROMPT_AFTER_MS = 8_000L
    private val inFlight = AtomicInteger(0)
    @Volatile private var lastEventAt = SystemClock.elapsedRealtime()

    fun started(parts: Int) {
        inFlight.addAndGet(parts)
        lastEventAt = SystemClock.elapsedRealtime()
    }

    fun sentCallback() {
        inFlight.updateAndGet { maxOf(0, it - 1) }
        lastEventAt = SystemClock.elapsedRealtime()
    }

    /** A part has been handed to Android but no "sent" callback came back: Android is probably waiting for the user. */
    fun waitingOnAndroid(): Boolean =
        inFlight.get() > 0 && SystemClock.elapsedRealtime() - lastEventAt > OS_PROMPT_AFTER_MS

    fun saturated(fullLimit: Boolean = false): Boolean {
        val limit = if (fullLimit) FULL_LIMIT_PARTS_IN_FLIGHT else DEFAULT_PARTS_IN_FLIGHT
        if (inFlight.get() < limit) return false
        if (SystemClock.elapsedRealtime() - lastEventAt > STALE_MS) {
            inFlight.set(0)
            return false
        }
        return true
    }
}

class PhoneService : Service() {
    private val executor = Executors.newSingleThreadScheduledExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private var idleCycles = 0
    private var voiceWaitMaxMs = 0
    private var offlineCycles = 0
    @Volatile private var callWatch: PhoneStateListener? = null
    private var watchedTelephony: TelephonyManager? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var startedAtElapsed = 0L

    companion object {
        @Volatile var running = false
            private set
        @Volatile var state = "Gateway stopped"
        @Volatile var startedAtWall = 0L
            private set
        @Volatile var lastSyncAt = 0L
            private set
        val jobsHandled = AtomicLong(0)
        private const val CHANNEL = "phone-gateway"
        private const val NOTIFY_ID = 101
        private const val BACKLOG_PACE_MS = 100L
        private const val ACTIVE_POLL_MS = 2_000L
        private const val IDLE_POLL_MS = 5_000L
        private const val VOICE_REPOLL_MS = 300L
        private const val MAX_VOICE_WAIT_MS = 12_000
        private const val EMPTY_BEFORE_IDLE = 3
        private const val DISPATCH_WAKELOCK_MS = 20_000L
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Recents dismissal removes the UI, not this user-started foreground service.
        // Android handles sticky process restarts; never launch a second service when the UI disappears.
        if (!PhoneSettings.shouldRunGateway(this)) {
            // Someone called startForegroundService before the user tapped Start gateway.
            ensureChannel()
            val noop = buildNotification("Gateway not started")
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(NOTIFY_ID, noop, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            } else {
                startForeground(NOTIFY_ID, noop)
            }
            @Suppress("DEPRECATION")
            stopForeground(true)
            stopSelf(startId)
            return START_NOT_STICKY
        }
        if (running) return START_STICKY
        ensureChannel()
        val startup = buildNotification("Starting gateway…")
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFY_ID, startup, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIFY_ID, startup)
        }
        running = true
        SipDialerEngine.ensureStarted(this)
        jobsHandled.set(0)
        lastSyncAt = 0L
        startedAtElapsed = SystemClock.elapsedRealtime()
        startedAtWall = System.currentTimeMillis()
        state = "Connecting…"
        publishNotification(state)
        scheduleCycle(0)
        return START_STICKY
    }

    private fun scheduleCycle(delayMs: Long) {
        if (!running || executor.isShutdown) return
        try {
            executor.schedule({ cycle()?.let(::scheduleCycle) }, delayMs, TimeUnit.MILLISECONDS)
        } catch (_: java.util.concurrent.RejectedExecutionException) {
            // The gateway was stopped while this poll was completing.
        }
    }

    private fun offlineDelay(): Long {
        idleCycles = 0
        offlineCycles = minOf(3, offlineCycles + 1)
        return 5_000L * offlineCycles
    }

    private fun cycle(): Long? {
        if (!running || !PhoneSettings.shouldRunGateway(this) || Thread.currentThread().isInterrupted) return null
        try {
            if (!hasNetwork()) {
                state = "Waiting for internet"
                publishNotification(state)
                return offlineDelay()
            }
            val prefs = PhoneSettings.prefs(this)
            val address = prefs.getString("server", null)
            val token = PhoneSettings.token(this)
            if (address.isNullOrBlank() || token.isNullOrBlank()) {
                shutdownGateway("Phone unpaired")
                return null
            }
            ActivityHistory.maybePrune(this)
            for ((id, outcome, reason) in SmsJournal.pending(this)) {
                val result = JSONObject().put("status", outcome)
                if (outcome == "failed" && reason.isNotEmpty()) result.put("reason", reason)
                report(address, token, "/v1/handset/jobs/$id/result", result)
                SmsJournal.ack(this, id, outcome)
            }
            val serverChannels = GatewayStatus.serverChannels(this)
            if ("whatsapp" in serverChannels && WhatsAppAutomation.busy()) WhatsAppAutomation.expire(this)
            val requestedAt = SystemClock.elapsedRealtime()
            // At the soft SMS cap only calls are pulled; SMS jobs stay queued on the server and resume on their own.
            val smsReady = "sms" in serverChannels && GatewaySetup.smsGranted(this)
            val voiceReady = "voice" in serverChannels && GatewaySetup.phoneGranted(this)
            val smsOff = if (smsReady) SmsThrottle.off(this) else false
            val cap = if (smsReady) SmsThrottle.cap(this) else 0
            val smsPaused = cap > 0 && SmsThrottle.used(this) >= cap
            // WhatsApp needs an awake, unlocked screen to open the chat and confirm the send.
            val wanted = org.json.JSONArray()
            if (smsReady && !smsPaused && !SmsFlight.saturated(smsOff)) wanted.put("sms")
            if (voiceReady && callWatch == null &&
                getSystemService(TelecomManager::class.java)?.isInCall == false) wanted.put("voice")
            val whatsappChannel = "whatsapp" in serverChannels
            if (whatsappChannel && WhatsAppAutomation.ready(this) && !WhatsAppAutomation.busy()) {
                if (!WhatsAppAutomation.screenAvailable(this)) WhatsAppAutomation.wakeDisplay(this)
                if (WhatsAppAutomation.screenAvailable(this)) wanted.put("whatsapp")
            }
            val pullBody = JSONObject().put("channels", wanted)
            if (whatsappChannel) {
                pullBody.put("whatsapp_installed", WhatsAppAutomation.installed(this))
                pullBody.put("whatsapp_access_on", WhatsAppAutomation.enabled(this))
                pullBody.put("whatsapp_ready", WhatsAppAutomation.ready(this))
                pullBody.put("whatsapp_screen_available", WhatsAppAutomation.screenAvailable(this))
            }
            if ("voice" in serverChannels) {
                // Backend field names kept for API compatibility; they carry the built-in SIP dialer status.
                pullBody.put("bridge_cellular_ready", SipDialerEngine.isRegistered())
                pullBody.put("bridge_detail", SipDialerEngine.statusDetail().take(240))
            }
            // Do not hold mixed-mode polls: inbound SMS and WhatsApp need their normal cadence.
            val waitMs = if (serverChannels == setOf("voice") && wanted.optString(0) == "voice"
                && idleCycles >= EMPTY_BEFORE_IDLE) voiceWaitMaxMs else 0
            if (waitMs > 0) pullBody.put("wait_ms", waitMs)
            val response = try {
                PhoneSettings.post(address, "/v1/handset/pull", pullBody, token, readTimeoutMs = 5000 + waitMs)
            } catch (error: PhoneSettings.Rejected) {
                // The server might have rolled back to a version without the optional wait field.
                // Validation errors happen before a job is claimed.
                if (waitMs == 0 || error.code != 422) throw error
                voiceWaitMaxMs = 0
                pullBody.remove("wait_ms")
                PhoneSettings.post(address, "/v1/handset/pull", pullBody, token)
            }
            voiceWaitMaxMs = response.optInt("voice_wait_max_ms", 0).coerceIn(0, MAX_VOICE_WAIT_MS)
            val waitedMs = response.optLong("voice_waited_ms", 0).coerceIn(0, waitMs.toLong())
            offlineCycles = 0
            SimSipBridgeSync.maybeApply(this, response)
            PhoneSettings.acceptGatewayChannels(this, token, GatewayStatus.parse(response))
            val effectiveChannels = GatewayStatus.serverChannels(this)
            if ("voice" in effectiveChannels) SipDialerEngine.ensureStarted(this)
            // The website owns the sending limit; follow it so the app and the portal never disagree.
            if ("sms" in effectiveChannels) {
                response.optInt("sms_per_minute", 0).takeIf { it > 0 }?.let { SmsThrottle.setServerCap(this, it) }
            }
            lastSyncAt = System.currentTimeMillis()
            state = when {
                effectiveChannels.isEmpty() -> "Online · no services enabled"
                ("sms" in effectiveChannels && !GatewaySetup.smsGranted(this)) ||
                    ("voice" in effectiveChannels && !GatewaySetup.phoneGranted(this)) -> "Online · setup needed"
                smsPaused -> "Online · SMS paused (safety limit)"
                isCharging() -> "Online · ready · charging"
                else -> "Online · ready"
            }
            if (whatsappChannel && response.optBoolean("whatsapp_jobs_waiting") &&
                !WhatsAppAutomation.screenAvailable(this)) {
                WhatsAppAutomation.wakeDisplay(this)
                state = "Online · unlock phone for WhatsApp"
            }
            publishNotification(state)
            val job = response.optJSONObject("job")
            if (job == null) {
                // Do not transmit newly collected messages after SMS is remotely disabled.
                if ("sms" in effectiveChannels && GatewaySetup.smsGranted(this)) flushInbound(address, token)
                idleCycles = minOf(EMPTY_BEFORE_IDLE, idleCycles + 1)
                return when {
                    waitMs > 0 && waitedMs >= 500 && voiceWaitMaxMs > 0 -> VOICE_REPOLL_MS
                    idleCycles >= EMPTY_BEFORE_IDLE -> IDLE_POLL_MS
                    else -> ACTIVE_POLL_MS
                }
            }
            idleCycles = 0
            if (!running || !PhoneSettings.shouldRunGateway(this) || Thread.currentThread().isInterrupted) return null
            if (SystemClock.elapsedRealtime() - requestedAt - waitedMs >= response.optLong("dispatch_seconds") * 1000) {
                SmsJournal.fail(this, job.getString("id"), sms = job.optString("channel") != "voice")
                return BACKLOG_PACE_MS
            }
            val channel = job.optString("channel")
            acquireDispatchWakeLock()
            val started = when {
                channel !in effectiveChannels -> false
                channel == "sms" -> send(job)
                channel == "voice" -> dial(job)
                channel == "whatsapp" -> sendWhatsApp(job)
                else -> false
            }
            if (started) jobsHandled.incrementAndGet()
            if ("sms" in effectiveChannels && GatewaySetup.smsGranted(this)) flushInbound(address, token)
            return BACKLOG_PACE_MS
        } catch (_: PhoneSettings.AccessDenied) {
            PhoneSettings.clear(this)
            shutdownGateway("Phone unpaired on website")
            return null
        } catch (_: Exception) {
            if (running) {
                state = "Offline · reconnecting"
                publishNotification(state)
                return offlineDelay()
            }
            return null
        }
    }

    private fun flushInbound(address: String, token: String) {
        for (inbound in InboundJournal.pending(this).take(25)) {
            if (!PhoneSettings.shouldRunGateway(this) || "sms" !in GatewayStatus.serverChannels(this)) return
            val id = inbound.getString("id")
            try {
                PhoneSettings.post(address, "/v1/handset/inbound", JSONObject()
                    .put("id", id)
                    .put("sender", inbound.getString("sender"))
                    .put("message", inbound.optString("message"))
                    .put("received_at", inbound.optString("received_at")), token)
                InboundJournal.ack(this, id)
            } catch (error: PhoneSettings.Rejected) {
                if (error.transient) throw error
                if (error.code == 403) {
                    // The portal changed the setting between /pull and this report. Refresh on the next pull.
                    InboundJournal.discardPending(this)
                    return
                }
                InboundJournal.discard(this, id)
            }
        }
    }

    /**
     * Sends one outcome to the gateway. If the gateway refuses it for good (for example the job was already closed, or an
     * older gateway does not know a failure reason) the report is dropped so that one bad entry can never stop the phone
     * from sending the messages behind it. Network trouble and "busy, try later" answers still propagate and are retried.
     */
    private fun report(address: String, token: String, path: String, body: JSONObject) {
        try {
            PhoneSettings.post(address, path, body, token)
        } catch (error: PhoneSettings.Rejected) {
            if (error.transient) throw error
            if (error.code == 422 && body.has("reason")) {
                // An older gateway may not know the specific reason: say "failed" without it rather than lose the outcome.
                body.remove("reason")
                try {
                    PhoneSettings.post(address, path, body, token)
                    return
                } catch (again: PhoneSettings.Rejected) {
                    if (again.transient) throw again
                }
            }
            android.util.Log.w("HTTPPhone", "Gateway refused a report (HTTP ${error.code}); dropped so sending can continue")
        }
    }

    private fun shutdownGateway(reason: String) {
        running = false
        PhoneSettings.prefs(this).edit().putBoolean("autostart", false).apply()
        state = reason
        publishNotification(reason)
        try {
            executor.shutdownNow()
        } catch (_: Exception) {
        }
        SipDialerEngine.stop()
        releaseWakeLock()
        stopSelf()
    }

    private fun sendWhatsApp(job: JSONObject): Boolean {
        val started = WhatsAppAutomation.start(
            this, job.getString("id"), job.getString("recipient"), job.getString("body"),
        )
        if (started) {
            state = "Online · sending WhatsApp"
            publishNotification(state)
        }
        return started
    }

    private fun send(job: JSONObject): Boolean {
        val id = job.getString("id")
        try {
            if (checkSelfPermission(Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) {
                SmsJournal.fail(this, id, "permission", sms = true)
                return false
            }
            val slot = resolveSimSlot(job)
            val sms = try {
                smsManager(slot)
            } catch (error: IllegalArgumentException) {
                SmsJournal.fail(this, id, "sim_unavailable", sms = true)
                return false
            }
            val parts = sms.divideMessage(job.getString("body"))
            if (parts.size !in 1..24) {
                SmsJournal.fail(this, id, "message_too_long", sms = true)
                return false
            }
            if (!SmsJournal.begin(this, id, parts.size, PhoneSettings.maskContact(job.optString("recipient")))) return false
            SmsThrottle.record(this, id, parts.size)
            val sent = ArrayList(parts.indices.map { callback(id, "sent", it) })
            val delivered = ArrayList(parts.indices.map { callback(id, "delivered", it) })
            if (!running || !PhoneSettings.shouldRunGateway(this) || Thread.currentThread().isInterrupted) return false
            SmsFlight.started(parts.size)
            try {
                sms.sendMultipartTextMessage(job.getString("recipient"), null, parts, sent, delivered)
            } catch (error: RuntimeException) {
                repeat(parts.size) { SmsFlight.sentCallback() }
                throw error
            }
            state = "Online · sending SMS · SIM ${slot ?: "default"}"
            publishNotification(state)
            return true
        } catch (error: SecurityException) {
            android.util.Log.w("HTTPPhone", "SMS send rejected: ${error.javaClass.simpleName}")
            SmsJournal.fail(this, id, "permission", sms = true)
        } catch (error: IllegalArgumentException) {
            android.util.Log.w("HTTPPhone", "SMS send rejected: ${error.javaClass.simpleName}")
            SmsJournal.fail(this, id, "invalid_message", sms = true)
        } catch (error: IllegalStateException) {
            android.util.Log.w("HTTPPhone", "SMS send rejected: ${error.javaClass.simpleName}")
            SmsJournal.fail(this, id, sms = true)
        } catch (error: RuntimeException) {
            android.util.Log.w("HTTPPhone", "SMS send rejected: ${error.javaClass.simpleName}")
            SmsJournal.fail(this, id, sms = true)
            state = "Android send outcome unknown"
            publishNotification(state)
        }
        return false
    }

    private fun dial(job: JSONObject): Boolean {
        val id = job.getString("id")
        try {
            if (checkSelfPermission(Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
                SmsJournal.fail(this, id, "permission")
                return false
            }
            if (!SmsJournal.beginVoice(this, id, PhoneSettings.maskContact(job.optString("recipient")))) return false
            val telecom = checkNotNull(getSystemService(TelecomManager::class.java))
            val slot = resolveSimSlot(job)
            val extras = Bundle()
            if (slot != null) {
                val handle = phoneAccountHandle(slot)
                if (handle == null && (!job.isNull("sim_slot") || telecom.callCapablePhoneAccounts.size > 1)) {
                    SmsJournal.fail(this, id, "sim_unavailable")
                    return false
                }
                extras.putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, handle)
            }
            val latch = CountDownLatch(1)
            var launchError: Exception? = null
            val launch = Runnable {
                try {
                    check(running && PhoneSettings.shouldRunGateway(this) && !telecom.isInCall) { "Gateway stopped or phone already in call" }
                    if (job.optBoolean("relay_fallback")) FallbackCallAudio.begin(this@PhoneService)
                    watchCall(id, slot, job.optBoolean("relay_fallback"))
                    telecom.placeCall(Uri.fromParts("tel", job.getString("recipient"), null), extras)
                } catch (error: Exception) {
                    clearCallWatch()
                    launchError = error
                } finally {
                    latch.countDown()
                }
            }
            mainHandler.post(launch)
            if (!latch.await(8, TimeUnit.SECONDS)) {
                mainHandler.removeCallbacks(launch)
                error("Dial launch timed out")
            }
            launchError?.let { throw it }
            state = "Online · dialing · SIM ${slot ?: "default"}"
            publishNotification(state)
            return true
        } catch (_: SecurityException) {
            FallbackCallAudio.end(this)
            SmsJournal.fail(this, id, "permission")
        } catch (_: IllegalStateException) {
            FallbackCallAudio.end(this)
            SmsJournal.fail(this, id, "dial_failed")
        } catch (_: RuntimeException) {
            FallbackCallAudio.end(this)
            SmsJournal.fail(this, id, "dial_failed")
        } catch (_: InterruptedException) {
            FallbackCallAudio.end(this)
            SmsJournal.fail(this, id, "dial_failed")
            Thread.currentThread().interrupt()
        }
        return false
    }

    /** API job sim_slot wins; otherwise the phone's Connected SIM picker. */
    private fun resolveSimSlot(job: JSONObject): Int? {
        if (!job.isNull("sim_slot")) {
            val slot = job.optInt("sim_slot", 0)
            if (slot in 1..3) return slot
        }
        val selected = PhoneSettings.prefs(this).getInt("sim_slot", 0)
        return selected.takeIf { it in 1..3 }
    }

    private fun phoneAccountHandle(slot: Int): android.telecom.PhoneAccountHandle? {
        if (checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) return null
        val telecom = getSystemService(android.telecom.TelecomManager::class.java) ?: return null
        val subscriptions = getSystemService(SubscriptionManager::class.java) ?: return null
        val info = try {
            subscriptions.getActiveSubscriptionInfoForSimSlotIndex(slot - 1)
        } catch (_: SecurityException) {
            null
        } ?: return null
        return try {
            telecom.callCapablePhoneAccounts.firstOrNull { handle ->
                val telephony = getSystemService(TelephonyManager::class.java)
                if (Build.VERSION.SDK_INT >= 30 && telephony?.getSubscriptionId(handle) == info.subscriptionId) {
                    true
                } else {
                    handle.id == info.subscriptionId.toString() || handle.id == info.iccId
                }
            }
        } catch (_: SecurityException) {
            null
        }
    }

    @Suppress("DEPRECATION")
    private fun watchCall(id: String, slot: Int?, relayFallback: Boolean = false) {
        val base = checkNotNull(getSystemService(TelephonyManager::class.java))
        val telephony = if (slot != null && checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED) {
            val subscriptions = getSystemService(SubscriptionManager::class.java)
            val info = try {
                subscriptions?.getActiveSubscriptionInfoForSimSlotIndex(slot - 1)
            } catch (_: SecurityException) {
                null
            }
            if (info != null && Build.VERSION.SDK_INT >= 24) base.createForSubscriptionId(info.subscriptionId) else base
        } else base
        clearCallWatch()
        var sawOffhook = false
        val listener = object : PhoneStateListener() {
            override fun onCallStateChanged(state: Int, phoneNumber: String?) {
                when (state) {
                    TelephonyManager.CALL_STATE_OFFHOOK -> {
                        sawOffhook = true
                        SmsJournal.setStatus(this@PhoneService, id, "answered")
                    }
                    TelephonyManager.CALL_STATE_IDLE -> if (sawOffhook) {
                        SmsJournal.setStatus(this@PhoneService, id, "completed")
                        if (callWatch === this) clearCallWatch()
                    } else if (relayFallback && callWatch === this) {
                        clearCallWatch()
                    }
                }
            }
        }
        watchedTelephony = telephony
        callWatch = listener
        telephony.listen(listener, PhoneStateListener.LISTEN_CALL_STATE)
        mainHandler.postDelayed({
            if (callWatch === listener && !sawOffhook) {
                SmsJournal.fail(this, id, "dial_failed")
                clearCallWatch()
            }
        }, 25_000)
    }

    @Suppress("DEPRECATION")
    private fun clearCallWatch() {
        FallbackCallAudio.end(this)
        callWatch?.let { watchedTelephony?.listen(it, PhoneStateListener.LISTEN_NONE) }
        watchedTelephony = null
        callWatch = null
    }

    @Suppress("DEPRECATION")
    private fun smsManager(slot: Int?): SmsManager {
        if (slot == null) {
            val defaultId = SubscriptionManager.getDefaultSmsSubscriptionId()
            require(SubscriptionManager.isValidSubscriptionId(defaultId)) { "Set a default SMS SIM in Android settings." }
            return SmsManager.getSmsManagerForSubscriptionId(defaultId)
        }
        val subscriptions = getSystemService(SubscriptionManager::class.java)
        val subscription = subscriptions.getActiveSubscriptionInfoForSimSlotIndex(slot - 1)
            ?: throw IllegalArgumentException("SIM slot $slot unavailable")
        return SmsManager.getSmsManagerForSubscriptionId(subscription.subscriptionId)
    }

    private fun callback(id: String, type: String, index: Int): PendingIntent {
        val intent = Intent(this, SmsResult::class.java).setData(Uri.parse("httpphone://sms/$id/$type/$index"))
        return PendingIntent.getBroadcast(this, 0, intent, PendingIntent.FLAG_IMMUTABLE)
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT < 26) return
        val notifications = getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannel(
            NotificationChannel(CHANNEL, "HTTPPhone gateway", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Keeps the phone gateway online for SMS and calls"
                setShowBadge(false)
            }
        )
    }

    private fun buildNotification(text: String): Notification {
        val openApp = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val builder = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, CHANNEL) else Notification.Builder(this)
        return builder
            .setSmallIcon(android.R.drawable.stat_notify_chat)
            .setContentTitle("HTTPPhone gateway is running")
            .setContentText(text)
            .setContentIntent(openApp)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE)
            .build()
    }

    @Volatile private var lastNotificationText: String? = null

    private fun publishNotification(text: String) {
        // The poll loop republishes on each cycle; only touch SystemUI when the visible text actually changed.
        if (text == lastNotificationText) return
        lastNotificationText = text
        try {
            getSystemService(NotificationManager::class.java).notify(NOTIFY_ID, buildNotification(text))
        } catch (_: Exception) {
        }
    }

    private fun acquireDispatchWakeLock() {
        val power = getSystemService(PowerManager::class.java) ?: return
        val lock = wakeLock ?: power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "httpphone:gateway").apply {
            setReferenceCounted(false)
        }.also { wakeLock = it }
        lock.acquire(DISPATCH_WAKELOCK_MS)
    }

    private fun releaseWakeLock() {
        try {
            if (wakeLock?.isHeld == true) wakeLock?.release()
        } catch (_: Exception) {
        }
        wakeLock = null
    }

    private fun hasNetwork(): Boolean {
        val connectivity = getSystemService(ConnectivityManager::class.java) ?: return true
        val network = connectivity.activeNetwork ?: return false
        val caps = connectivity.getNetworkCapabilities(network) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    private fun isCharging(): Boolean {
        val intent = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return false
        val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        return status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
    }

    override fun onDestroy() {
        running = false
        mainHandler.removeCallbacksAndMessages(null)
        clearCallWatch()
        executor.shutdownNow()
        releaseWakeLock()
        if (state != "Phone unpaired on website") state = "Gateway stopped"
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}

class SmsResult : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val segments = intent.data?.pathSegments ?: return
        if (segments.size != 3) return
        val index = segments[2].toIntOrNull() ?: return
        if (segments[1] == "sent") SmsFlight.sentCallback()
        if (resultCode != Activity.RESULT_OK) {
            // Result codes are operational diagnostics only; recipients and message text are never logged.
            android.util.Log.w("HTTPPhone", "SMS ${segments[1]} callback part=$index resultCode=$resultCode")
        }
        // RESULT_ERROR_LIMIT_EXCEEDED (5): Android's "sending a large number of SMS" safety prompt was shown and not accepted.
        if (segments[1] == "sent" && resultCode == 5) GatewaySetup.noteSmsLimit(context)
        else if (segments[1] == "sent" && resultCode == Activity.RESULT_OK) GatewaySetup.clearSmsLimit(context)
        SmsJournal.record(context, segments[0], segments[1], index, resultCode == Activity.RESULT_OK, resultCode)
    }
}

object SmsJournal {
    private const val PREFIX = "job_"
    @Volatile private var pendingDirty = true

    @Synchronized
    fun begin(context: Context, id: String, count: Int, to: String = ""): Boolean {
        val prefs = PhoneSettings.prefs(context)
        if (prefs.contains(PREFIX + id)) return false
        pendingDirty = true
        return prefs.edit().putString(
            PREFIX + id,
            JSONObject().put("n", count).put("created", System.currentTimeMillis()).put("to", to).toString()
        ).commit()
    }

    @Synchronized
    fun beginVoice(context: Context, id: String, to: String = ""): Boolean {
        val prefs = PhoneSettings.prefs(context)
        if (prefs.contains(PREFIX + id)) return false
        pendingDirty = true
        return prefs.edit().putString(
            PREFIX + id,
            JSONObject().put("created", System.currentTimeMillis()).put("status", "ringing").put("to", to).toString()
        ).commit()
    }

    @Synchronized
    fun setStatus(context: Context, id: String, status: String) {
        val entry = read(context, id) ?: return
        if (entry.optString("status") in setOf("failed", "completed", "delivered")) return
        pendingDirty = true
        PhoneSettings.prefs(context).edit().putString(PREFIX + id, entry.put("status", status).toString()).commit()
    }

    @Synchronized
    fun fail(context: Context, id: String, reason: String = "", sms: Boolean = false) {
        val prefs = PhoneSettings.prefs(context)
        val entry = read(context, id)
            ?: JSONObject().put("created", System.currentTimeMillis()).also { if (sms) it.put("kind", "sms") }
        if (reason.isNotEmpty() && !entry.has("reason")) entry.put("reason", reason)
        pendingDirty = true
        prefs.edit().putString(PREFIX + id, entry.put("status", "failed").toString()).commit()
    }

    @Synchronized
    fun record(context: Context, id: String, type: String, index: Int, success: Boolean, resultCode: Int = Activity.RESULT_OK) {
        val entry = read(context, id) ?: return
        val count = entry.optInt("n")
        if (index !in 0 until count || entry.optString("status") in setOf("failed", "delivered")) return
        if (!success) {
            entry.put("status", "failed")
            if (!entry.has("reason")) {
                entry.put("reason", if (type == "sent") ActivityHistory.reasonFor(resultCode) else "delivery_failed")
            }
        } else {
            entry.put(type + index, true)
            if ((0 until count).all { entry.optBoolean("delivered" + it) }) entry.put("status", "delivered")
            else if ((0 until count).all { entry.optBoolean("sent" + it) }) entry.put("status", "sent")
        }
        pendingDirty = true
        PhoneSettings.prefs(context).edit().putString(PREFIX + id, entry.toString()).commit()
    }

    @Synchronized
    fun pending(context: Context): List<Triple<String, String, String>> {
        if (!pendingDirty) return emptyList()
        val prefs = PhoneSettings.prefs(context)
        // Entries past the reporting window stay in the history; ActivityHistory.prune() removes them after 30 days.
        val stale = System.currentTimeMillis() - 48 * 3600 * 1000L
        val found = prefs.all.mapNotNull { (key, raw) ->
            if (!key.startsWith(PREFIX) || raw !is String) return@mapNotNull null
            // Cheap skip for the common case (finished and already reported) so a long history costs no JSON parsing.
            if (raw.contains("\"reported\":\"delivered\"") && raw.contains("\"status\":\"delivered\"")) return@mapNotNull null
            val entry = try { JSONObject(raw) } catch (_: Exception) { return@mapNotNull null }
            val outcome = entry.optString("status")
            if (entry.optLong("created") >= stale && outcome.isNotEmpty() && outcome != entry.optString("reported")) {
                Triple(key.removePrefix(PREFIX), outcome, ActivityHistory.serverReason(entry.optString("reason")))
            } else null
        }
        if (found.isEmpty()) pendingDirty = false
        return found
    }

    @Synchronized
    fun ack(context: Context, id: String, outcome: String) {
        val entry = read(context, id) ?: return
        PhoneSettings.prefs(context).edit().putString(PREFIX + id, entry.put("reported", outcome).toString()).commit()
    }

    private fun read(context: Context, id: String): JSONObject? =
        PhoneSettings.prefs(context).getString(PREFIX + id, null)?.let { JSONObject(it) }
}
