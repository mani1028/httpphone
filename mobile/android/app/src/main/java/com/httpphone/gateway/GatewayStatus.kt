package com.httpphone.gateway

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.os.Build
import org.json.JSONObject
import java.util.Calendar

/** Outbound SMS entries carry a part count ("n"); ones that failed before sending are tagged kind=sms instead. */
fun JSONObject.isSmsEntry(): Boolean = has("n") || optString("kind") == "sms"

/**
 * First-run setup state, plus what Android's SMS rate limit has told us.
 * Kept in its own preferences file so pairing/forgetting a workspace never resets setup or the SMS safety setting.
 */
object GatewaySetup {
    private const val FILE = "gateway_setup"
    // How long the Home banner stays relevant after Android blocked a send (cleared sooner by the next successful send).
    private const val LIMIT_WINDOW_MS = 10 * 60 * 1000L

    fun store(context: Context) = context.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    private fun granted(context: Context, permission: String) =
        context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    fun smsGranted(context: Context) =
        granted(context, Manifest.permission.SEND_SMS) && granted(context, Manifest.permission.RECEIVE_SMS) &&
            granted(context, Manifest.permission.READ_PHONE_STATE)

    fun phoneGranted(context: Context) =
        granted(context, Manifest.permission.CALL_PHONE) && granted(context, Manifest.permission.READ_PHONE_STATE)

    fun notificationsRequired() = Build.VERSION.SDK_INT >= 33

    fun notificationsGranted(context: Context) =
        !notificationsRequired() || granted(context, Manifest.permission.POST_NOTIFICATIONS)

    /** Data Saver is on and this app is not exempt, so Android blocks its background network access. */
    fun backgroundDataRestricted(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < 24) return false
        val connectivity = context.getSystemService(ConnectivityManager::class.java) ?: return false
        return connectivity.restrictBackgroundStatus == ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED
    }

    /** "off" = Data Saver is off, "exempt" = Data Saver on but this app is allowed, "restricted" = blocked. */
    fun backgroundDataState(context: Context): String {
        if (Build.VERSION.SDK_INT < 24) return "off"
        val connectivity = context.getSystemService(ConnectivityManager::class.java) ?: return "off"
        return when (connectivity.restrictBackgroundStatus) {
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED -> "restricted"
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_WHITELISTED -> "exempt"
            else -> "off"
        }
    }

    fun requiredReady(context: Context): Boolean {
        val channels = GatewayStatus.serverChannels(context)
        return notificationsGranted(context)
            && ("sms" !in channels || smsGranted(context))
            && ("voice" !in channels || phoneGranted(context))
    }

    fun allReady(context: Context) = requiredReady(context)
        && PhoneSettings.isBatteryUnrestricted(context)
        && !backgroundDataRestricted(context)

    fun setupDone(context: Context): Boolean {
        val prefs = store(context)
        if (prefs.getBoolean("setup_done", false)) return true
        // Nothing left to ask for: record it so the checklist is never shown again unprompted.
        if (GatewayStatus.channelsKnown(context) && allReady(context)) {
            prefs.edit().putBoolean("setup_done", true).apply()
            return true
        }
        return false
    }

    fun markSetupDone(context: Context) {
        store(context).edit().putBoolean("setup_done", true).apply()
    }

    /** Android answered RESULT_ERROR_LIMIT_EXCEEDED: it is waiting for (or was refused) permission to send many SMS. */
    fun noteSmsLimit(context: Context) {
        store(context).edit().putLong("sms_limit_at", System.currentTimeMillis()).apply()
    }

    fun clearSmsLimit(context: Context) {
        val prefs = store(context)
        if (prefs.getLong("sms_limit_at", 0L) != 0L) prefs.edit().putLong("sms_limit_at", 0L).apply()
    }

    /** Wall-clock time of the last limit hit, or 0 if none is still relevant. */
    fun smsLimitAt(context: Context): Long {
        val at = store(context).getLong("sms_limit_at", 0L)
        return if (at != 0L && System.currentTimeMillis() - at < LIMIT_WINDOW_MS) at else 0L
    }
}

/** Channel flags set by the portal per phone; the gateway echoes them on each pull. */
object GatewayStatus {
    private const val LEGACY_FILE = "gateway_status"
    const val KEY = "server_channels"
    private val supported = setOf("sms", "voice", "whatsapp")

    private fun cached(context: Context): String? {
        val prefs = PhoneSettings.prefs(context)
        if (!prefs.contains("token")) return null
        return prefs.getString(KEY, null)
            ?: context.getSharedPreferences(LEGACY_FILE, Context.MODE_PRIVATE).getString(KEY, null)
    }

    fun channelsKnown(context: Context): Boolean = cached(context) != null

    fun serverChannels(context: Context): Set<String> =
        cached(context)?.split(",")?.filter { it in supported }?.toSet().orEmpty()

    fun parse(response: JSONObject): Set<String>? {
        response.optJSONArray("enabled_channels")?.let { items ->
            return (0 until items.length()).map { items.optString(it) }.filter { it in supported }.toSet()
        }
        return response.optJSONObject("channels")?.let { flags ->
            supported.filter { flags.optBoolean(it, false) }.toSet()
        }
    }

    fun clearLegacy(context: Context) {
        context.getSharedPreferences(LEGACY_FILE, Context.MODE_PRIVATE).edit().remove(KEY).apply()
    }
}

/**
 * Soft throttle that keeps the phone under Android's own limit (SmsUsageMonitor: 30 SMS parts per 60 seconds for
 * apps that are not the default SMS app) so the OS never has to ask for permission. While the cap is reached the
 * gateway only pulls voice jobs; SMS jobs stay queued on the server (until their own deadline) and are sent as soon
 * as the one-minute window frees up.
 */
object SmsThrottle {
    const val WINDOW_MS = 60 * 1000L
    /** Used until the gateway has told this phone its limit; matches the gateway's default. */
    const val DEFAULT_CAP = 15
    /** Never pace above this: Android asks the user for permission after about 30 SMS parts a minute. */
    const val ANDROID_CEILING = 25
    private const val LEGACY_KEY = "sms_cap_per_min"
    private const val SERVER_KEY = "sms_cap_server"
    private const val OFF_KEY = "sms_cap_off"

    private class Sent(val id: String, val at: Long, val parts: Int)

    private val window = ArrayDeque<Sent>()
    private var seeded = false

    /** True when the owner turned the safety limit off on this phone (earlier versions stored that as a cap of 0). */
    fun off(context: Context): Boolean {
        val prefs = GatewaySetup.store(context)
        return if (prefs.contains(OFF_KEY)) prefs.getBoolean(OFF_KEY, false)
        else prefs.contains(LEGACY_KEY) && prefs.getInt(LEGACY_KEY, DEFAULT_CAP) == 0
    }

    /** The sending limit set on the website, held to Android's ceiling; the default until the first sync. */
    fun serverCap(context: Context): Int =
        GatewaySetup.store(context).getInt(SERVER_KEY, DEFAULT_CAP).coerceIn(1, ANDROID_CEILING)

    /** Messages (SMS parts) per minute this phone may send; 0 means the throttle is off. */
    fun cap(context: Context): Int = if (off(context)) 0 else serverCap(context)

    /** Called with the value the gateway returns on every pull, so the website setting is the single source. */
    fun setServerCap(context: Context, cap: Int) {
        val next = cap.coerceIn(1, ANDROID_CEILING)
        val prefs = GatewaySetup.store(context)
        if (prefs.getInt(SERVER_KEY, -1) != next) prefs.edit().putInt(SERVER_KEY, next).apply()
    }

    /** 0 turns the safety limit off; any other value follows the website's limit. */
    fun setCap(context: Context, cap: Int) {
        require(cap in -1..100) { "SMS limit must be 0 (off) or follow the website." }
        GatewaySetup.store(context).edit().putBoolean(OFF_KEY, cap == 0).apply()
    }

    @Synchronized
    fun record(context: Context, id: String, parts: Int) {
        seed(context)
        if (window.none { it.id == id }) window.addLast(Sent(id, System.currentTimeMillis(), parts))
    }

    @Synchronized
    fun used(context: Context): Int {
        seed(context)
        trim()
        return window.sumOf { it.parts }
    }

    /** When the cap is currently reached, the wall-clock time at which sending can resume; otherwise 0. */
    @Synchronized
    fun resumeAt(context: Context, cap: Int): Long {
        if (cap <= 0) return 0L
        seed(context)
        trim()
        var remaining = window.sumOf { it.parts }
        if (remaining < cap) return 0L
        for (entry in window) {
            remaining -= entry.parts
            if (remaining < cap) return entry.at + WINDOW_MS
        }
        return 0L
    }

    private fun trim() {
        val cutoff = System.currentTimeMillis() - WINDOW_MS
        while (window.isNotEmpty() && window.first().at < cutoff) window.removeFirst()
    }

    private fun seed(context: Context) {
        if (seeded) return
        seeded = true
        val cutoff = System.currentTimeMillis() - WINDOW_MS
        val found = mutableListOf<Sent>()
        for ((key, value) in PhoneSettings.prefs(context).all) {
            if (!key.startsWith("job_") || value !is String) continue
            val entry = try { JSONObject(value) } catch (_: Exception) { continue }
            val parts = entry.optInt("n", 0)
            if (parts > 0 && entry.optLong("created") >= cutoff) {
                found += Sent(key.removePrefix("job_"), entry.optLong("created"), parts)
            }
        }
        found.sortedBy { it.at }.forEach { window.addLast(it) }
    }
}

/** Today's totals for the Home tab, cached briefly so the 1.5 s status poll does not rescan the whole journal. */
object TodayStats {
    private const val CACHE_MS = 3_000L
    private var callsAt = 0L
    private var smsAt = 0L
    private var calls: JSONObject? = null
    private var sms: JSONObject? = null

    @Synchronized
    fun get(context: Context, channels: Set<String>): Pair<JSONObject?, JSONObject?> {
        val now = android.os.SystemClock.elapsedRealtime()
        if ("voice" in channels && (calls == null || now - callsAt >= CACHE_MS)) {
            calls = PhoneSettings.todayActivity(context)
            callsAt = now
        }
        if ("sms" in channels && (sms == null || now - smsAt >= CACHE_MS)) {
            sms = PhoneSettings.todaySms(context)
            smsAt = now
        }
        return calls.takeIf { "voice" in channels } to sms.takeIf { "sms" in channels }
    }
}

/**
 * Paged, filterable view over the local job journal (job_* for outbound SMS/calls, in_* for inbound SMS), plus the
 * bounded retention that keeps this history from growing without limit.
 */
object ActivityHistory {
    const val RETAIN_MS = 30L * 24 * 3600 * 1000
    const val MAX_ENTRIES = 5000
    const val MAX_PAGE = 50
    private const val PRUNE_EVERY_MS = 60 * 60 * 1000L
    private const val UNREPORTED_STALE_MS = 48 * 3600 * 1000L

    @Volatile private var lastPrune = 0L

    private val reasonText = mapOf(
        "sms_limit" to "Blocked by Android's SMS limit. Tap Allow on the Android prompt.",
        "radio_off" to "Phone radio is off (airplane mode?).",
        "no_service" to "No mobile service.",
        "invalid_message" to "Android rejected the message or number.",
        "generic_failure" to "Android reported a send failure.",
        "delivery_failed" to "The carrier reported the message was not delivered.",
        "permission" to "A required phone permission is missing. Open Settings in this app and allow it.",
        "sim_unavailable" to "The selected SIM is not available. Check the SIM in this app.",
        "message_too_long" to "The message is too long to send as one SMS.",
        "dial_failed" to "Android could not start the call.",
    )

    /** Server-visible subset of reasons (see PhoneResult.reason in the API). */
    fun serverReason(reason: String): String = when (reason) {
        "sms_limit", "radio_off", "no_service", "invalid_message", "generic_failure",
        "permission", "sim_unavailable", "delivery_failed", "message_too_long", "dial_failed",
        "whatsapp_missing", "whatsapp_access_off", "not_on_whatsapp", "whatsapp_timeout", "whatsapp_unconfirmed" -> reason
        "" -> ""
        else -> "generic_failure"
    }

    fun reasonFor(resultCode: Int): String = when (resultCode) {
        5 -> "sms_limit" // SmsManager.RESULT_ERROR_LIMIT_EXCEEDED
        2 -> "radio_off" // RESULT_ERROR_RADIO_OFF
        4 -> "no_service" // RESULT_ERROR_NO_SERVICE
        3 -> "invalid_message" // RESULT_ERROR_NULL_PDU
        else -> "generic_failure"
    }

    private fun dayStart(): Long = Calendar.getInstance().apply {
        set(Calendar.HOUR_OF_DAY, 0)
        set(Calendar.MINUTE, 0)
        set(Calendar.SECOND, 0)
        set(Calendar.MILLISECOND, 0)
    }.timeInMillis

    /** Start of a date range in epoch milliseconds (0 = no limit); shared with the gateway-backed history. */
    fun sinceMillis(range: String): Long = since(range, System.currentTimeMillis())

    private fun since(range: String, now: Long): Long = when (range) {
        "today" -> dayStart()
        "7d" -> now - 7L * 24 * 3600 * 1000
        "30d" -> now - 30L * 24 * 3600 * 1000
        else -> 0L
    }

    private fun matchesStatus(kind: String, status: String, item: JSONObject): Boolean {
        if (status == "all" || status.isBlank()) return true
        val state = item.optString("status")
        return when (kind) {
            "messages" -> when (status) {
                "inbound" -> item.optString("kind") == "inbound"
                "sent" -> item.optString("kind") == "sms" && (state == "sent" || state == "delivered")
                "delivered" -> item.optString("kind") == "sms" && state == "delivered"
                "failed" -> item.optString("kind") == "sms" && state == "failed"
                else -> false
            }
            else -> when (status) {
                "answered" -> state == "answered" || state == "completed"
                "failed" -> state == "failed"
                "unanswered" -> state !in setOf("answered", "completed", "failed")
                else -> false
            }
        }
    }

    private fun matchesQuery(query: String, item: JSONObject): Boolean {
        val needle = query.trim().lowercase()
        if (needle.isEmpty()) return true
        if (item.optString("id").lowercase().contains(needle)) return true
        val digits = needle.filter { it.isDigit() }
        if (digits.isNotEmpty() && digits.length == needle.filter { it.isLetterOrDigit() }.length) {
            return item.optString("detail").filter { it.isDigit() }.contains(digits)
        }
        return item.optString("detail").lowercase().contains(needle)
    }

    private fun parse(key: String, raw: String): JSONObject? = try {
        val entry = JSONObject(raw)
        when {
            key.startsWith("job_") -> {
                val sms = entry.isSmsEntry()
                val state = entry.optString("status").ifBlank { "pending" }
                JSONObject()
                    .put("id", key.removePrefix("job_"))
                    .put("kind", if (sms) "sms" else "call")
                    .put("status", state)
                    .put("detail", entry.optString("to").let { to ->
                        if (to.isBlank()) (if (sms) "Outbound SMS" else "Outbound call") else "To $to"
                    })
                    .put("created", entry.optLong("created"))
                    .put("reason", reasonText[entry.optString("reason")] ?: "")
            }
            key.startsWith("in_") -> JSONObject()
                .put("id", entry.optString("id", key.removePrefix("in_")))
                .put("kind", "inbound")
                .put("status", if (entry.optBoolean("reported")) "forwarded" else "queued")
                .put("detail", PhoneSettings.maskContact(entry.optString("sender")).let { from ->
                    if (from.isBlank() || from == "Number hidden") "Inbound SMS" else "From $from"
                })
                .put("created", entry.optLong("created"))
                .put("reason", "")
            else -> null
        }
    } catch (_: Exception) {
        null
    }

    fun page(
        context: Context, kind: String, status: String, query: String, range: String, offset: Int, limit: Int,
    ): JSONObject {
        require(kind == "messages" || kind == "calls") { "Unknown activity kind." }
        maybePrune(context)
        val now = System.currentTimeMillis()
        val from = since(range, now)
        val matches = ArrayList<JSONObject>()
        for ((key, value) in PhoneSettings.prefs(context).all) {
            if (value !is String || !(key.startsWith("job_") || key.startsWith("in_"))) continue
            val item = parse(key, value) ?: continue
            val itemKind = item.optString("kind")
            if (kind == "messages" && itemKind == "call") continue
            if (kind == "calls" && itemKind != "call") continue
            if (item.optLong("created") < from) continue
            if (!matchesStatus(kind, status, item) || !matchesQuery(query, item)) continue
            matches += item
        }
        matches.sortWith(compareByDescending<JSONObject> { it.optLong("created") }.thenBy { it.optString("id") })
        val safeLimit = limit.coerceIn(1, MAX_PAGE)
        val safeOffset = offset.coerceAtLeast(0)
        val slice = matches.drop(safeOffset).take(safeLimit)
        return JSONObject()
            .put("items", org.json.JSONArray(slice))
            .put("total", matches.size)
            .put("hasMore", safeOffset + slice.size < matches.size)
    }

    fun maybePrune(context: Context) {
        val now = System.currentTimeMillis()
        if (now - lastPrune < PRUNE_EVERY_MS) return
        lastPrune = now
        prune(context)
    }

    /**
     * Drops entries older than 30 days, then trims to the newest 5000. Only entries that can no longer be reported
     * (already acknowledged, or past the 48 h reporting window) are eligible, so a pending result is never lost.
     * Inbound message bodies are dropped once they cannot be sent again; only the sender and time are kept.
     */
    @Synchronized
    fun prune(context: Context) {
        val prefs = PhoneSettings.prefs(context)
        val now = System.currentTimeMillis()
        class Row(val key: String, val created: Long, val done: Boolean)
        val rows = ArrayList<Row>()
        val edit = prefs.edit()
        var changed = false
        for ((key, value) in prefs.all) {
            if (value !is String || !(key.startsWith("job_") || key.startsWith("in_"))) continue
            val entry = try { JSONObject(value) } catch (_: Exception) { edit.remove(key); changed = true; continue }
            val created = entry.optLong("created")
            val stale = created < now - UNREPORTED_STALE_MS
            val done = if (key.startsWith("in_")) entry.optBoolean("reported") else {
                val state = entry.optString("status")
                state.isNotEmpty() && state == entry.optString("reported")
            }
            if (key.startsWith("in_") && (done || stale) && entry.has("message")) {
                entry.remove("message")
                edit.putString(key, entry.toString())
                changed = true
            }
            if (created < now - RETAIN_MS) {
                edit.remove(key)
                changed = true
            } else {
                rows += Row(key, created, done || stale)
            }
        }
        if (rows.size > MAX_ENTRIES) {
            val excess = rows.size - MAX_ENTRIES
            rows.filter { it.done }.sortedBy { it.created }.take(excess).forEach {
                edit.remove(it.key)
                changed = true
            }
        }
        if (changed) edit.apply()
    }
}
