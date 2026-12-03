package com.httpphone.gateway

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import android.util.Base64
import java.security.MessageDigest

/** Queues inbound SMS for the paired workspace while the companion is installed. */
class SmsInbox : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        if ("sms" !in GatewayStatus.serverChannels(context)) return
        val parts = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
        if (parts.isEmpty()) return
        val sender = parts[0].displayOriginatingAddress?.trim().orEmpty()
        if (sender.isEmpty()) return
        val body = parts.joinToString("") { it.displayMessageBody.orEmpty() }
        val receivedAt = parts[0].timestampMillis.toString()
        val digest = MessageDigest.getInstance("SHA-256")
            .digest("$sender|$receivedAt|$body".toByteArray(Charsets.UTF_8))
        val id = "in-" + Base64.encodeToString(digest, Base64.NO_WRAP or Base64.URL_SAFE or Base64.NO_PADDING)
            .take(40)
        InboundJournal.queue(context, id, sender, body, receivedAt)
    }
}

object InboundJournal {
    private const val PREFIX = "in_"

    @Synchronized
    fun queue(context: Context, id: String, sender: String, message: String, receivedAt: String) {
        val prefs = PhoneSettings.prefs(context)
        if ("sms" !in GatewayStatus.serverChannels(context) || prefs.contains(PREFIX + id)) return
        val payload = org.json.JSONObject()
            .put("id", id)
            .put("sender", sender.take(80))
            .put("message", message.take(12000))
            .put("received_at", receivedAt.take(80))
            .put("created", System.currentTimeMillis())
            .toString()
        prefs.edit().putString(PREFIX + id, payload).apply()
    }

    @Synchronized
    fun pending(context: Context): List<org.json.JSONObject> {
        val prefs = PhoneSettings.prefs(context)
        val stale = System.currentTimeMillis() - 48 * 3600 * 1000L
        return prefs.all.keys.filter { it.startsWith(PREFIX) }.mapNotNull { key ->
            val raw = prefs.getString(key, null) ?: return@mapNotNull null
            if (raw.contains("\"reported\":true")) return@mapNotNull null
            val entry = try {
                org.json.JSONObject(raw)
            } catch (_: Exception) {
                prefs.edit().remove(key).apply()
                return@mapNotNull null
            }
            // Past the reporting window: keep the history row; ActivityHistory.prune() removes it after 30 days.
            if (entry.optLong("created") < stale) return@mapNotNull null
            if (entry.optBoolean("reported")) return@mapNotNull null
            entry
        }
    }

    @Synchronized
    fun discardPending(context: Context) {
        val prefs = PhoneSettings.prefs(context)
        val editor = prefs.edit()
        var changed = false
        for ((key, raw) in prefs.all) {
            if (key.startsWith(PREFIX) && raw is String && !raw.contains("\"reported\":true")) {
                editor.remove(key)
                changed = true
            }
        }
        if (changed) editor.apply()
    }

    @Synchronized
    fun discard(context: Context, id: String) {
        PhoneSettings.prefs(context).edit().remove(PREFIX + id).apply()
    }

    @Synchronized
    fun ack(context: Context, id: String) {
        val prefs = PhoneSettings.prefs(context)
        val raw = prefs.getString(PREFIX + id, null) ?: return
        // Once forwarded, only the sender and time are kept for the history list; the message body is dropped.
        val entry = org.json.JSONObject(raw).put("reported", true)
        entry.remove("message")
        prefs.edit().putString(PREFIX + id, entry.toString()).apply()
    }
}

class BootStart : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (action != Intent.ACTION_BOOT_COMPLETED && action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        if (!PhoneSettings.shouldRunGateway(context)) return
        try {
            PhoneSettings.requireGatewayNotificationPermission(context)
            PhoneSettings.startGatewayService(context)
        } catch (_: IllegalStateException) {
            // Some Android builds restrict boot-time starts. Do not crash or keep retrying from the background.
            android.util.Log.w("HTTPPhone", "Android did not start the gateway after boot; open HTTPPhone to restart it.")
        } catch (_: SecurityException) {
            android.util.Log.w("HTTPPhone", "Gateway startup permissions unavailable after boot.")
        }
    }
}
