package com.httpphone.gateway

import android.accessibilityservice.AccessibilityService
import android.app.KeyguardManager
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

/**
 * Sends one WhatsApp message from the WhatsApp account already signed in on this phone.
 *
 * TESTING ONLY. WhatsApp's terms do not allow automated messaging from a personal account, so the account can be
 * restricted. The phone only does this when the user switches the service on in Android's Accessibility settings,
 * and it only reads WhatsApp's screen while a job is running.
 *
 * Flow: open https://wa.me/<number>?text=... inside WhatsApp, check the prefilled message, press Send,
 * then confirm that the box was emptied. Delivery is not visible here, so "sent" means Send was pressed and confirmed.
 */
class WhatsAppAutomation : AccessibilityService() {

    private class Pending(val id: String, val text: String, val started: Long) {
        var clickedAt = 0L
    }

    companion object {
        const val PACKAGE = "com.whatsapp"
        private const val TAG = "HTTPPhone"
        private const val OPEN_TIMEOUT_MS = 30_000L
        private const val CONFIRM_TIMEOUT_MS = 20_000L
        private const val SCREEN_WAKE_MS = 45_000L

        @Volatile private var instance: WhatsAppAutomation? = null
        @Volatile private var pending: Pending? = null
        @Volatile private var screenWakeLock: PowerManager.WakeLock? = null

        fun installed(context: Context): Boolean = try {
            context.packageManager.getPackageInfo(PACKAGE, 0)
            true
        } catch (_: PackageManager.NameNotFoundException) {
            false
        }

        fun enabled(context: Context): Boolean {
            val wanted = ComponentName(context, WhatsAppAutomation::class.java)
            val list = Settings.Secure.getString(context.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
                ?: return false
            return list.split(':').any { ComponentName.unflattenFromString(it) == wanted }
        }

        fun ready(context: Context): Boolean = installed(context) && enabled(context) && instance != null

        fun screenAvailable(context: Context): Boolean =
            context.getSystemService(PowerManager::class.java)?.isInteractive == true &&
                context.getSystemService(KeyguardManager::class.java)?.isKeyguardLocked == false

        /** Turns the display on and keeps it bright while a WhatsApp job runs. Cannot dismiss the lock screen. */
        fun wakeDisplay(context: Context) {
            val app = context.applicationContext
            val power = app.getSystemService(PowerManager::class.java) ?: return
            try {
                @Suppress("DEPRECATION")
                power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP, "httpphone:wa-pulse")
                    .apply {
                        acquire(500)
                        if (isHeld) release()
                    }
            } catch (_: Exception) {
            }
            holdScreenOn(app)
        }

        fun holdScreenOn(context: Context) {
            releaseScreenWake()
            val power = context.applicationContext.getSystemService(PowerManager::class.java) ?: return
            @Suppress("DEPRECATION")
            val flags = PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP or
                PowerManager.ON_AFTER_RELEASE
            try {
                screenWakeLock = power.newWakeLock(flags, "httpphone:whatsapp-screen").apply {
                    setReferenceCounted(false)
                    acquire(SCREEN_WAKE_MS)
                }
            } catch (_: Exception) {
            }
        }

        fun releaseScreenWake() {
            try {
                screenWakeLock?.let { if (it.isHeld) it.release() }
            } catch (_: Exception) {
            }
            screenWakeLock = null
        }

        fun busy(): Boolean = pending != null

        /** Starts one job. Returns false when it was failed at once; the journal already holds the reason. */
        @Synchronized
        fun start(context: Context, id: String, recipient: String, text: String): Boolean {
            val app = context.applicationContext
            SmsJournal.begin(app, id, 1, PhoneSettings.maskContact(recipient))
            if (!installed(app)) {
                SmsJournal.fail(app, id, "whatsapp_missing")
                return false
            }
            if (!screenAvailable(app)) {
                wakeDisplay(app)
                if (!screenAvailable(app)) {
                    SmsJournal.fail(app, id, "whatsapp_screen_locked")
                    return false
                }
            }
            holdScreenOn(app)
            val service = instance
            if (!enabled(app) || service == null) {
                SmsJournal.fail(app, id, "whatsapp_access_off")
                return false
            }
            pending = Pending(id, text, SystemClock.elapsedRealtime())
            if (!service.openChat(recipient.filter { it.isDigit() }, text)) {
                pending = null
                SmsJournal.fail(app, id, "whatsapp_timeout")
                return false
            }
            return true
        }

        /** Called on every gateway cycle so a job cannot wait forever when WhatsApp sends no window events. */
        @Synchronized
        fun expire(context: Context) {
            val current = pending ?: return
            val now = SystemClock.elapsedRealtime()
            if (current.clickedAt == 0L && !screenAvailable(context)) {
                finish(context, current, "failed", "whatsapp_screen_locked")
            } else if (current.clickedAt == 0L && now - current.started > OPEN_TIMEOUT_MS) {
                finish(context, current, "failed", "whatsapp_timeout")
            } else if (current.clickedAt > 0L && now - current.clickedAt > CONFIRM_TIMEOUT_MS) {
                val service = instance
                if (service != null && service.tryConfirmSend(current)) return
                finish(context, current, "failed", "whatsapp_unconfirmed")
            }
        }

        private fun finish(context: Context, current: Pending, outcome: String, reason: String = "") {
            pending = null
            releaseScreenWake()
            if (outcome == "sent") SmsJournal.setStatus(context, current.id, "sent")
            else SmsJournal.fail(context, current.id, reason)
            Log.i(TAG, "WhatsApp job ${current.id} $outcome $reason".trim())
        }
    }

    private fun openChat(digits: String, text: String): Boolean {
        val uri = Uri.parse("https://wa.me/$digits?text=" + Uri.encode(text))
        val intent = Intent(Intent.ACTION_VIEW, uri).setPackage(PACKAGE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return try {
            startActivity(intent)
            true
        } catch (_: ActivityNotFoundException) {
            false
        } catch (_: SecurityException) {
            false
        }
    }

    override fun onServiceConnected() {
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val current = pending ?: return
        if (event?.packageName?.toString() != PACKAGE || !screenAvailable(this)) return
        val root = rootInActiveWindow ?: return
        if (root.packageName?.toString() != PACKAGE) return
        val entry = WhatsAppSendHeuristics.findCompose(root)
        synchronized(Companion) {
            if (pending !== current) return
            if (current.clickedAt == 0L &&
                (!PhoneSettings.shouldRunGateway(applicationContext) || "whatsapp" !in GatewayStatus.serverChannels(applicationContext))) {
                finish(applicationContext, current, "failed")
                return
            }
            if (current.clickedAt > 0L) {
                if (WhatsAppSendHeuristics.sendLooksConfirmed(root, current.text, clickedSend = true)) {
                    finish(applicationContext, current, "sent")
                }
                return
            }
            if (entry == null) {
                if (root.findAccessibilityNodeInfosByText("is invalid").isNotEmpty()) {
                    finish(applicationContext, current, "failed", "not_on_whatsapp")
                }
                return
            }
            // Use the text prefilled by the chat link. Never type into an open chat or overwrite a draft.
            if (!WhatsAppSendHeuristics.composeShowsPendingMessage(entry.text, current.text)) return
            val send = root.findAccessibilityNodeInfosByViewId("$PACKAGE:id/send").firstOrNull { it.isVisibleToUser }
                ?: findNode(root) { it.isVisibleToUser && it.contentDescription?.toString().equals("Send", ignoreCase = true) }
                ?: return
            var target: AccessibilityNodeInfo? = send
            while (target != null && !target.isClickable) target = target.parent
            if (target?.isEnabled == true && target.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                current.clickedAt = SystemClock.elapsedRealtime()
            }
        }
    }

    private fun findNode(root: AccessibilityNodeInfo, match: (AccessibilityNodeInfo) -> Boolean): AccessibilityNodeInfo? {
        if (match(root)) return root
        for (index in 0 until root.childCount) {
            val child = root.getChild(index) ?: continue
            findNode(child, match)?.let { return it }
        }
        return null
    }

    /** Last-chance read of WhatsApp before declaring whatsapp_unconfirmed when window events stop. */
    private fun tryConfirmSend(current: Pending): Boolean {
        if (!screenAvailable(this)) return false
        val root = rootInActiveWindow ?: return false
        if (root.packageName?.toString() != PACKAGE) return false
        if (!WhatsAppSendHeuristics.sendLooksConfirmed(root, current.text, clickedSend = true)) return false
        synchronized(Companion) {
            if (pending !== current) return true
            finish(applicationContext, current, "sent")
        }
        return true
    }

    override fun onInterrupt() {}

    override fun onUnbind(intent: Intent?): Boolean {
        instance = null
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        super.onDestroy()
    }
}
