package com.httpphone.voicebridge

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.app.Service
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.ResultReceiver
import android.util.Log
import androidx.annotation.RequiresApi
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.Observer
import com.httpphone.voicebridge.adb.AdbNative
import com.httpphone.voicebridge.adb.AdbInvalidPairingCodeException
import com.httpphone.voicebridge.adb.AdbKeyException
import com.httpphone.voicebridge.adb.AdbMdns
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.net.ConnectException

/** Wireless-debug port discovery + pairing that survives leaving the setup screen briefly. */
@RequiresApi(30)
class VoiceBridgePairingService : Service() {
    private val mainHandler = Handler(Looper.getMainLooper())

    private fun promoteForeground(notification: Notification) {
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notification)
        }
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val port = MutableLiveData<Int>()
    private var adbMdns: AdbMdns? = null
    private var searching = false
    private var pairingInFlight = false
    private var lastAutoKey = ""
    private var lastPairError = ""
    private var clipboardWatch = false
    private var clipListener: ClipboardManager.OnPrimaryClipChangedListener? = null
    private var reconnectAttempt = 0
    private var reconnectBusy = false

    private val observer = Observer<Int> { p ->
        if (p > 0) mainHandler.post {
            VoiceBridgePrefs.setHintPairPort(applicationContext, p)
            VoiceBridgePrefs.savePairingDraft(applicationContext, p.toString(), VoiceBridgePrefs.loadPairingDraft(applicationContext).second)
            showPortNotification(p)
            maybeAutoPair(p)
        }
    }

    override fun onCreate() {
        super.onCreate()
        runCatching { AdbNative.ensureLoaded() }
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Voice bridge pairing", NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(null, null)
                setShowBadge(false)
            },
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        try {
            when (intent?.action) {
                ACTION_START -> if (skipPairingUseReconnect()) Unit else startSearch()
                ACTION_AUTO -> if (skipPairingUseReconnect()) Unit else {
                    startSearch()
                    showEntryNotification(intent.getIntExtra(EXTRA_PORT, 0))
                }
                ACTION_ENTRY -> if (skipPairingUseReconnect()) Unit
                else showEntryNotification(intent.getIntExtra(EXTRA_PORT, 0))
                ACTION_ONE_TAP -> if (skipPairingUseReconnect()) Unit else startOneTap()
                ACTION_RECONNECT -> startReconnect()
                ACTION_CONNECT_PORT -> applyConnectPort(intent.getIntExtra(EXTRA_CONNECT_PORT, 0))
                ACTION_WAIT_CODE -> if (skipPairingUseReconnect()) Unit
                else startWaitForPort(intent.getStringExtra(EXTRA_CODE).orEmpty())
                ACTION_STOP -> stopSelf()
                ACTION_PAIR -> if (skipPairingUseReconnect()) Unit else runPair(intent)
            }
        } catch (t: Throwable) {
            Log.e(TAG, "onStartCommand", t)
            stopSelf()
        }
        return START_NOT_STICKY
    }

    private fun runPair(intent: Intent) {
        pairingInFlight = true
        promoteForeground(workingNotification())
        val pairPort = intent.getIntExtra(EXTRA_PORT, -1)
        val code = intent.getStringExtra(EXTRA_CODE).orEmpty()
        val receiver = intent.getParcelableExtra(EXTRA_RECEIVER, ResultReceiver::class.java)
        if (pairPort <= 0 || code.length != 6) {
            lastPairError = "Need pairing port and 6-digit code."
            deliver(receiver, RESULT_ERR, lastPairError)
            finishPairingFg(success = false)
            return
        }
        val loadErr = runCatching { AdbNative.ensureLoaded() }.exceptionOrNull()
        if (loadErr != null) {
            lastPairError = pairingErrorMessage(loadErr)
            deliver(receiver, RESULT_ERR, lastPairError)
            finishPairingFg(success = false)
            return
        }
        scope.launch(Dispatchers.IO) {
            val outcome = VoiceBridgePairing.pair(applicationContext, pairPort, code)
            mainHandler.post {
                if (outcome.isSuccess) {
                    VoiceBridgePrefs.markWirelessPaired(applicationContext)
                    stopSearch()
                    stopClipboardWatch()
                    VoiceBridgePairingOverlay.hide()
                    VoiceBridge.startHelperIfPossible(applicationContext) { _, _ -> }
                    deliver(receiver, RESULT_OK, "Paired")
                    finishPairingFg(success = true)
                } else {
                    lastAutoKey = ""
                    lastPairError = pairingErrorMessage(outcome.exceptionOrNull())
                    if (shouldReconnectInsteadOfPair(lastPairError)) {
                        VoiceBridgePrefs.markWirelessPaired(applicationContext)
                        stopSearch()
                        stopClipboardWatch()
                        deliver(receiver, RESULT_OK, "Already paired — reconnecting")
                        startReconnect()
                    } else {
                        deliver(receiver, RESULT_ERR, lastPairError)
                        finishPairingFg(success = false)
                    }
                }
            }
        }
    }

    private fun finishPairingFg(success: Boolean) {
        pairingInFlight = false
        if (success) {
            @Suppress("DEPRECATION")
            stopForeground(true)
            stopSelf()
            return
        }
        if (VoiceBridge.wirelessPaired(applicationContext)) {
            startReconnect()
            return
        }
        if (!searching) startSearch()
        val hint = VoiceBridgePrefs.hintPairPort(this)
        val detail = lastPairError.ifBlank { "Try again — keep the Android Pair popup open." }
        promoteForeground(
            codeEntryNotification(
                hint,
                "Pairing failed",
                detail,
            ),
        )
    }

    private fun startOneTap() {
        startSearch()
        promoteForeground(oneTapNotification())
    }

    private fun applyConnectPort(port: Int) {
        if (port <= 0) return
        VoiceBridge.saveConnectPort(applicationContext, port)
        promoteForeground(reconnectNotification("Using port $port — starting (wait up to 90s)…"))
        if (reconnectBusy) return
        if (reconnectAttempt == 0) startReconnect() else tryReconnect()
    }

    private fun startReconnect() {
        mainHandler.removeCallbacks(reconnectRunnable)
        reconnectAttempt = 0
        promoteForeground(reconnectNotification())
        tryReconnect()
    }

    private val reconnectRunnable = Runnable { tryReconnect() }

    private fun maxReconnectAttempts() =
        if (VoiceBridgePrefs.manualConnectPort(applicationContext) > 0) 2 else 3

    private fun tryReconnect() {
        if (reconnectBusy) return
        if (!VoiceBridgeIntents.wirelessDebuggingOn(applicationContext)) {
            VoiceBridgePrefs.clearManualConnectPort(applicationContext)
            promoteForeground(wirelessDebuggingOffNotification())
            return
        }
        reconnectBusy = true
        VoiceBridge.startHelperIfPossible(applicationContext) { ok, detail ->
            mainHandler.post {
                reconnectBusy = false
                if (!ok && detail.contains("connect", ignoreCase = true)) {
                    VoiceBridgePrefs.clearManualConnectPort(applicationContext)
                }
                when {
                    ok || VoiceBridge.isHelperRunning() -> {
                        reconnectAttempt = 0
                        VoiceBridge.onHelperStarted?.invoke(applicationContext)
                        @Suppress("DEPRECATION")
                        stopForeground(true)
                        stopSelf()
                    }
                    reconnectAttempt < maxReconnectAttempts() -> {
                        reconnectAttempt++
                        promoteForeground(
                            reconnectNotification("Attempt $reconnectAttempt failed. $detail"),
                        )
                        mainHandler.postDelayed(reconnectRunnable, 12_000L)
                    }
                    else -> promoteForeground(
                        reconnectNotification(
                            "$detail Turn Wireless debugging ON, note the new port, tap Connect port once.",
                        ),
                    )
                }
            }
        }
    }

    private fun wirelessDebuggingOffNotification(): Notification {
        val open = PendingIntent.getActivity(
            this,
            95,
            Intent("android.settings.WIRELESS_DEBUGGING_SETTINGS")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Wireless debugging is OFF")
            .setContentText("Turn it ON, wait for IP address & Port, then tap Connect voice again.")
            .setOngoing(true)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Open settings", open).build())
            .build()
    }

    private fun reconnectNotification(detail: String = ""): Notification {
        val saved = VoiceBridgePrefs.manualConnectPort(applicationContext)
        val builder = Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Starting voice helper")
            .setContentText(
                when {
                    detail.isNotBlank() -> detail.take(280)
                    saved > 0 -> "Port $saved saved. Keep Wireless debugging ON — do not re-enter the port."
                    else -> "httpphone is already paired. Enter connect port once if needed."
                },
            )
            .setOngoing(true)
        if (saved <= 0) {
            val connectPortInput = RemoteInput.Builder(VoiceBridgePairingReceiver.EXTRA_REMOTE_CONNECT_PORT)
                .setLabel("e.g. 43325 from IP address & Port")
                .build()
            val connectPortReply = PendingIntent.getBroadcast(
                this,
                91,
                VoiceBridgePairingReceiver.replyConnectPortIntent(this),
                replyPendingFlags(),
            )
            builder.addAction(
                Notification.Action.Builder(null, "Connect port", connectPortReply)
                    .addRemoteInput(connectPortInput)
                    .build(),
            )
        }
        return builder.build()
    }

    private fun startWaitForPort(code: String) {
        val normalized = normalizePairCode(code) ?: return
        VoiceBridgePrefs.saveCodeOnly(applicationContext, normalized)
        lastAutoKey = ""
        if (!searching) startSearch()
        promoteForeground(waitingPortNotification(normalized))
        val hint = VoiceBridgePrefs.hintPairPort(this)
        if (hint > 0) maybeAutoPair(hint)
    }

    private fun waitingPortNotification(code: String): Notification =
        Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Pairing with code ${code.take(2)}****")
            .setContentText("Keep the Android Pair popup open — connecting when port appears…")
            .setOngoing(true)
            .build()

    private fun startClipboardWatch() {
        if (clipboardWatch) return
        clipboardWatch = true
        val cm = getSystemService(ClipboardManager::class.java) ?: return
        clipListener = ClipboardManager.OnPrimaryClipChangedListener {
            val text = cm.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
            val parsed = parsePortAndCode(text) ?: return@OnPrimaryClipChangedListener
            mainHandler.post {
                VoiceBridgePrefs.savePairingDraft(applicationContext, parsed.first.toString(), parsed.second)
                queuePair(parsed.first, parsed.second)
            }
        }
        cm.addPrimaryClipChangedListener(clipListener)
    }

    private fun stopClipboardWatch() {
        if (!clipboardWatch) return
        clipboardWatch = false
        val cm = getSystemService(ClipboardManager::class.java)
        clipListener?.let { cm?.removePrimaryClipChangedListener(it) }
        clipListener = null
    }

    private fun queuePair(pairPort: Int, code: String) {
        if (pairingInFlight) return
        runPair(
            Intent(this, VoiceBridgePairingService::class.java)
                .setAction(ACTION_PAIR)
                .putExtra(EXTRA_PORT, pairPort)
                .putExtra(EXTRA_CODE, code),
        )
    }

    private fun oneTapNotification(): Notification {
        val hint = VoiceBridgePrefs.hintPairPort(this)
        val openPair = PendingIntent.getActivity(
            this,
            6,
            VoiceBridgeQuickPairActivity.intent(this),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val codeInput = RemoteInput.Builder(VoiceBridgePairingReceiver.EXTRA_REMOTE_CODE)
            .setLabel("6-digit code from popup")
            .build()
        val codeReply = PendingIntent.getBroadcast(
            this,
            7,
            VoiceBridgePairingReceiver.replyCodeIntent(this, hint),
            replyPendingFlags(),
        )
        val comboInput = RemoteInput.Builder(VoiceBridgePairingReceiver.EXTRA_REMOTE_COMBO)
            .setLabel("Or port+code: 46373 972210")
            .build()
        val comboReply = PendingIntent.getBroadcast(
            this,
            8,
            VoiceBridgePairingReceiver.replyComboIntent(this, hint),
            replyPendingFlags(),
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Connect voice — stay in Settings")
            .setContentText("Pair popup open → swipe down → Code only")
            .setStyle(
                Notification.BigTextStyle().bigText(
                    "Do not leave Wireless debugging.\n" +
                        "1. Pair with pairing code (popup showing port + 6 digits).\n" +
                        "2. Swipe down → Code only → enter the 6 digits only.\n" +
                        "HTTPPhone finds the port automatically — codes will not mismatch.",
                ),
            )
            .setOngoing(true)
            .setContentIntent(openPair)
            .addAction(Notification.Action.Builder(null, "Code only", codeReply).addRemoteInput(codeInput).build())
            .addAction(Notification.Action.Builder(null, "Port + code", comboReply).addRemoteInput(comboInput).build())
            .addAction(Notification.Action.Builder(null, "Help", openPair).build())
            .build()
    }

    private fun maybeAutoPair(pairPort: Int) {
        if (pairingInFlight || pairPort <= 0) return
        val (_, draftCode) = VoiceBridgePrefs.loadPairingDraft(applicationContext)
        val code = normalizePairCode(draftCode) ?: return
        val key = "$pairPort:$code"
        if (key == lastAutoKey) return
        lastAutoKey = key
        pairingInFlight = true
        runPair(
            Intent(this, VoiceBridgePairingService::class.java)
                .setAction(ACTION_PAIR)
                .putExtra(EXTRA_PORT, pairPort)
                .putExtra(EXTRA_CODE, code),
        )
    }

    private fun deliver(receiver: ResultReceiver?, code: Int, message: String) {
        receiver?.send(code, Bundle().apply { putString(EXTRA_MESSAGE, message) })
        if (receiver == null) {
            notifyResult(
                if (code == RESULT_OK) "Paired" else "Pairing failed",
                message,
            )
        }
    }

    /** Paired workstations do not need pairing port/code again — only mDNS connect + Shizuku starter. */
    private fun skipPairingUseReconnect(): Boolean {
        if (!VoiceBridge.wirelessPaired(applicationContext)) return false
        startReconnect()
        return true
    }

    private fun shouldReconnectInsteadOfPair(detail: String): Boolean =
        VoiceBridge.wirelessPaired(applicationContext) ||
            detail.contains("reject", ignoreCase = true) ||
            detail.contains("already", ignoreCase = true)

    private fun startSearch() {
        if (VoiceBridge.wirelessPaired(applicationContext)) {
            startReconnect()
            return
        }
        if (searching) return
        searching = true
        promoteForeground(searchingNotification())
        adbMdns = AdbMdns(this, AdbMdns.TLS_PAIRING, port).also { it.start() }
        mainHandler.post { port.observeForever(observer) }
    }

    private fun showPortNotification(pairPort: Int) {
        postCodeEntryNotification(
            "Pairing port $pairPort",
            "Swipe down → tap Enter pairing code",
            pairPort,
        )
    }

    private fun showEntryNotification(hintPort: Int) {
        promoteForeground(codeEntryNotification(hintPort))
    }

    private fun postCodeEntryNotification(title: String, text: String, hintPort: Int) {
        getSystemService(NotificationManager::class.java).notify(
            NOTIF_ID,
            codeEntryNotification(hintPort, title, text),
        )
    }

    private fun codeEntryNotification(
        hintPort: Int,
        title: String = "Enter wireless debug pairing code",
        text: String = "While on Wireless debugging: swipe down → tap here",
    ): Notification {
        val port = hintPort.takeIf { it > 0 } ?: VoiceBridgePrefs.hintPairPort(this)
        val portLabel = if (port > 0) {
            "Port $port ready — enter code or use “Pair now”"
        } else {
            "Open Pair popup — then “Pair now” e.g. 45677 873344"
        }
        val formIntent = PendingIntent.getActivity(
            this,
            3,
            VoiceBridgePairingDialogActivity.intent(this, port),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val overlay = PendingIntent.getBroadcast(
            this,
            0,
            VoiceBridgePairingReceiver.showOverlayIntent(this, port),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val comboInput = RemoteInput.Builder(VoiceBridgePairingReceiver.EXTRA_REMOTE_COMBO)
            .setLabel("45677 873344 (port then code)")
            .build()
        val comboReply = PendingIntent.getBroadcast(
            this,
            port + 1,
            VoiceBridgePairingReceiver.replyComboIntent(this, port),
            replyPendingFlags(),
        )
        val codeInput = RemoteInput.Builder(VoiceBridgePairingReceiver.EXTRA_REMOTE_CODE)
            .setLabel("6-digit code")
            .build()
        val codeReply = PendingIntent.getBroadcast(
            this,
            port + 2,
            VoiceBridgePairingReceiver.replyCodeIntent(this, port),
            replyPendingFlags(),
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title)
            .setContentText(portLabel)
            .setStyle(Notification.BigTextStyle().bigText("$portLabel\nDo not leave Settings or the popup closes."))
            .setContentIntent(formIntent)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, "Open form", formIntent).build())
            .addAction(
                Notification.Action.Builder(null, "Pair now", comboReply)
                    .addRemoteInput(comboInput)
                    .build(),
            )
            .addAction(
                Notification.Action.Builder(null, "Code only", codeReply)
                    .addRemoteInput(codeInput)
                    .build(),
            )
            .addAction(Notification.Action.Builder(null, "Floating bar", overlay).build())
            .build()
    }

    private fun replyPendingFlags(): Int =
        PendingIntent.FLAG_UPDATE_CURRENT or
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0

    private fun notifyResult(title: String, text: String) {
        getSystemService(NotificationManager::class.java).notify(
            NOTIF_ID,
            Notification.Builder(this, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .build(),
        )
    }

    private fun stopSearch() {
        searching = false
        adbMdns?.stop()
        mainHandler.post { runCatching { port.removeObserver(observer) } }
    }

    override fun onDestroy() {
        stopClipboardWatch()
        stopSearch()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun searchingNotification(): Notification =
        Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Pair wireless debugging")
            .setContentText("On Android: Pair device with pairing code — then enter port + code in HTTPPhone")
            .build()

    private fun workingNotification(): Notification =
        Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Pairing…")
            .setContentText("Keep the Android pairing popup open")
            .setOngoing(true)
            .build()

    companion object {
        const val RESULT_OK = 1
        const val RESULT_ERR = 2
        const val EXTRA_MESSAGE = "message"

        /** Port on the main Wireless debugging screen (IP address & Port), not the Pair popup. */
        fun parseConnectPort(raw: String): Int? {
            val trimmed = raw.trim()
            if (trimmed.isEmpty()) return null
            val afterColon = trimmed.substringAfterLast(':', trimmed).filter { it.isDigit() }
            val port = afterColon.toIntOrNull() ?: trimmed.filter { it.isDigit() }.toIntOrNull()
            return port?.takeIf { it in 1024..65535 }
        }

        fun normalizePairCode(raw: String): String? {
            val digits = raw.filter { it.isDigit() }
            return if (digits.length == 6) digits else null
        }

        fun parsePortAndCode(raw: String): Pair<Int, String>? {
            val trimmed = raw.trim()
            if (trimmed.isEmpty()) return null
            val parts = trimmed.split(Regex("\\s+"))
            if (parts.size >= 2) {
                val p = parts[0].filter { it.isDigit() }.toIntOrNull()
                val c = normalizePairCode(parts[1])
                if (p != null && c != null) return p to c
            }
            val digits = trimmed.filter { it.isDigit() }
            if (digits.length >= 8) {
                val c = normalizePairCode(digits.takeLast(6)) ?: return null
                val p = digits.dropLast(6).toIntOrNull() ?: return null
                return p to c
            }
            return null
        }

        fun pairingErrorMessage(error: Throwable?): String = when {
            error is AdbInvalidPairingCodeException ->
                "Wrong code or pairing popup closed. Android gives a NEW port+code each time you open Pair — use one popup only."
            error is ConnectException ->
                "Cannot reach that port. Use the port inside the pairing popup — not the main wireless debugging IP port."
            error is AdbKeyException -> "Key storage error — restart HTTPPhone."
            error is UnsatisfiedLinkError -> "Voice bridge library missing — update HTTPPhone from the portal."
            error?.message?.contains("conscrypt", ignoreCase = true) == true ->
                "Secure pairing failed — install the latest HTTPPhone from the portal and try again."
            error?.message?.contains("observeForever", ignoreCase = true) == true ->
                "Internal threading error — update HTTPPhone and retry after pairing."
            else -> error?.message ?: "Pairing failed"
        }

        private const val TAG = "VoiceBridgePair"
        private const val CHANNEL_ID = "voice_bridge_pairing"
        private const val NOTIF_ID = 77
        private const val ACTION_START = "start"
        private const val ACTION_AUTO = "auto"
        private const val ACTION_ENTRY = "entry"
        private const val ACTION_ONE_TAP = "one_tap"
        private const val ACTION_RECONNECT = "reconnect"
        private const val ACTION_CONNECT_PORT = "connect_port"
        private const val EXTRA_CONNECT_PORT = "adb_connect_port"
        const val ACTION_WAIT_CODE = "wait_code"
        private const val ACTION_STOP = "stop"
        private const val ACTION_PAIR = "pair"
        private const val EXTRA_PORT = "pair_port"
        private const val EXTRA_CODE = "pair_code"
        private const val EXTRA_RECEIVER = "pair_receiver"

        fun startIntent(context: Context) =
            Intent(context, VoiceBridgePairingService::class.java).setAction(ACTION_START)

        /** mDNS + notification; auto-pairs when port appears and a code is already saved. */
        fun autoIntent(context: Context, hintPort: Int = 0) =
            Intent(context, VoiceBridgePairingService::class.java)
                .setAction(ACTION_AUTO)
                .putExtra(EXTRA_PORT, hintPort)

        fun oneTapIntent(context: Context) =
            Intent(context, VoiceBridgePairingService::class.java).setAction(ACTION_ONE_TAP)

        fun reconnectIntent(context: Context) =
            Intent(context, VoiceBridgePairingService::class.java).setAction(ACTION_RECONNECT)

        fun connectPortIntent(context: Context, port: Int) =
            Intent(context, VoiceBridgePairingService::class.java)
                .setAction(ACTION_CONNECT_PORT)
                .putExtra(EXTRA_CONNECT_PORT, port)

        fun waitForPortIntent(context: Context, code: String) =
            Intent(context, VoiceBridgePairingService::class.java)
                .setAction(ACTION_WAIT_CODE)
                .putExtra(EXTRA_CODE, code)

        /** Ongoing notification with code entry while the user stays on Wireless debugging. */
        fun entryIntent(context: Context, hintPort: Int = 0) =
            Intent(context, VoiceBridgePairingService::class.java)
                .setAction(ACTION_ENTRY)
                .putExtra(EXTRA_PORT, hintPort)

        fun stopIntent(context: Context) =
            Intent(context, VoiceBridgePairingService::class.java).setAction(ACTION_STOP)

        fun pairIntent(context: Context, pairPort: Int, code: String, receiver: ResultReceiver?) =
            Intent(context, VoiceBridgePairingService::class.java)
                .setAction(ACTION_PAIR)
                .putExtra(EXTRA_PORT, pairPort)
                .putExtra(EXTRA_CODE, code)
                .apply { receiver?.let { putExtra(EXTRA_RECEIVER, it) } }
    }
}