package com.httpphone.voicebridge

import android.content.Context
import android.os.Build
import android.util.Log
import androidx.lifecycle.MutableLiveData
import com.httpphone.voicebridge.adb.AdbClient
import com.httpphone.voicebridge.adb.AdbKey
import com.httpphone.voicebridge.adb.AdbKeyException
import com.httpphone.voicebridge.adb.AdbMdns
import com.httpphone.voicebridge.adb.PreferenceAdbKeyStore
import com.httpphone.voicebridge.starter.Starter
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume

internal object VoiceBridgeServer {
    private const val TAG = "VoiceBridgeServer"
    private const val SHELL_TIMEOUT_MS = 90_000L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val startMutex = Mutex()

    fun start(context: Context, onDone: (Boolean, String) -> Unit) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            onDone(false, "Android 11+ required")
            return
        }
        scope.launch {
            val result = runCatching {
                startMutex.withLock {
                    withTimeout(SHELL_TIMEOUT_MS) {
                        runStarter(context)
                    }
                }
            }
            onDone(
                result.isSuccess,
                result.fold(
                    { it },
                    {
                        when (it) {
                            is AdbKeyException -> "ADB key error: ${it.cause?.message ?: it.message}"
                            is kotlinx.coroutines.TimeoutCancellationException ->
                                "Voice helper timed out (often stuck at killing old process). " +
                                    "Toggle Wireless debugging OFF then ON, reopen HTTPPhone, tap Connect voice once."
                            else -> summarizeFailure(it.message ?: it.toString())
                        }
                    },
                ),
            )
            if (result.isSuccess) Log.i(TAG, "Privileged helper started")
            else Log.w(TAG, "Start failed: ${result.exceptionOrNull()}")
        }
    }

    private fun summarizeFailure(raw: String): String {
        val oneLine = raw.lineSequence().firstOrNull { it.contains("fatal:", ignoreCase = true) }
            ?: raw.lineSequence().lastOrNull { it.isNotBlank() }
            ?: raw
        return oneLine.take(200)
    }

    private suspend fun runStarter(context: Context): String {
        if (!VoiceBridgeIntents.wirelessDebuggingOn(context)) {
            VoiceBridgePrefs.clearManualConnectPort(context)
            error(
                "Wireless debugging is OFF. Turn it ON in Developer options, wait for IP address & Port, " +
                    "then enter that port once in the HTTPPhone notification.",
            )
        }
        val port = discoverConnectPort(context)
            ?: error(
                "Wireless debugging connect port not found. Copy the port from IP address & Port " +
                    "into the HTTPPhone notification once.",
            )
        val key = AdbKey(PreferenceAdbKeyStore(VoiceBridgePrefs.adb(context)), "httpphone")
        // Wireless adb shell cannot execute scripts under device-protected app data (MIUI); use external start.sh only.
        Starter.writeSdcardFiles(context)
        val command = "${Starter.sdcardCommand} --apk=${context.applicationInfo.sourceDir}"
        val log = try {
            runShell(port, key, command)
        } catch (_: java.net.ConnectException) {
            VoiceBridgePrefs.clearManualConnectPort(context)
            error(
                "No listener on port $port. Keep Wireless debugging ON and enter the current port from Settings " +
                    "(it changes when you toggle debugging).",
            )
        }
        if (!log.contains("shizuku_starter exit with 0")) {
            error(summarizeFailure(log.ifBlank { "starter did not report success" }))
        }
        return "started"
    }

    private fun runShell(port: Int, key: AdbKey, command: String): String {
        val log = StringBuilder()
        AdbClient("127.0.0.1", port, key).use { client ->
            client.connect()
            client.shellCommand(command) { log.append(String(it)) }
        }
        return log.toString()
    }

    private suspend fun discoverConnectPort(context: Context): Int? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return null
        val manual = VoiceBridgePrefs.manualConnectPort(context).takeIf { it > 0 }
        if (manual != null) return manual
        val live = MutableLiveData<Int>()
        val mdns = AdbMdns(context, AdbMdns.TLS_CONNECT, live)
        mdns.start()
        val cached = VoiceBridgePrefs.lastConnectPort(context).takeIf { it > 0 }
        return try {
            withContext(Dispatchers.Main) {
                live.value?.takeIf { it > 0 }?.let {
                    VoiceBridgePrefs.setLastConnectPort(context, it)
                    return@withContext it
                }
                withTimeoutOrNull(12_000) {
                    suspendCancellableCoroutine { cont ->
                        val observer = object : androidx.lifecycle.Observer<Int> {
                            override fun onChanged(value: Int) {
                                if (value > 0) {
                                    VoiceBridgePrefs.setLastConnectPort(context, value)
                                    live.removeObserver(this)
                                    mdns.stop()
                                    cont.resume(value)
                                }
                            }
                        }
                        live.observeForever(observer)
                        cont.invokeOnCancellation {
                            live.removeObserver(observer)
                            mdns.stop()
                        }
                    }
                }
            } ?: cached
        } finally {
            mdns.stop()
        }
    }
}