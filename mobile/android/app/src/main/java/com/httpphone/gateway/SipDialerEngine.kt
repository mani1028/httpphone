package com.httpphone.gateway

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.util.Log
import io.github.sparkcyf.voicesipagent.sip.SipAccount
import io.github.sparkcyf.voicesipagent.sip.SipConfig
import io.github.sparkcyf.voicesipagent.sip.SipLog
import io.github.sparkcyf.voicesipagent.sip.SipUserAgent
import io.github.sparkcyf.voicesipagent.voice.CallLeg
import io.github.sparkcyf.voicesipagent.voice.HangupCause
import io.github.sparkcyf.voicesipagent.voice.LegDirection
import io.github.sparkcyf.voicesipagent.voice.LegState
import io.github.sparkcyf.voicesipagent.voice.MediaPort
import io.github.sparkcyf.voicesipagent.voice.Party
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

/** Pure-Kotlin configuration helpers tested on the JVM without Android framework classes. */
object SipDialerConfig {
    const val MODE_BUILTIN = "builtin"
    const val DEFAULT_PORT = 5060

    data class Account(
        val server: String,
        val port: Int,
        val username: String,
        val password: String,
        val domain: String,
    )

    /** The built-in SIP dialer is the only voice path; any stored/legacy mode value maps to it. */
    fun normalizeMode(@Suppress("UNUSED_PARAMETER") raw: String?): String = MODE_BUILTIN

    fun validate(server: String?, port: Int, username: String?, password: String?, domain: String?): Account {
        val cleanServer = server?.trim().orEmpty()
        val cleanUser = username?.trim().orEmpty()
        val cleanPass = password.orEmpty()
        val cleanDomain = domain?.trim().orEmpty().ifBlank { cleanServer }
        require(cleanServer.isNotBlank()) { "SIP server host is required." }
        require(!cleanServer.any { it.isWhitespace() }) { "SIP server host cannot contain spaces." }
        require(port in 1..65535) { "SIP port must be between 1 and 65535." }
        require(cleanUser.isNotBlank()) { "SIP username is required." }
        require(!cleanUser.any { it.isWhitespace() }) { "SIP username cannot contain spaces." }
        require(cleanPass.isNotEmpty()) { "SIP password is required." }
        return Account(cleanServer, port, cleanUser, cleanPass, cleanDomain)
    }

    fun normalizeTarget(raw: String?): String {
        val trimmed = raw?.trim().orEmpty()
        require(trimmed.isNotBlank()) { "Enter a number or SIP extension to dial." }
        val withoutScheme = trimmed.removePrefix("sip:").removePrefix("SIP:")
        val userPart = withoutScheme.substringBefore("@").trim()
        require(userPart.isNotBlank()) { "Enter a valid number or SIP extension." }
        require(userPart.length <= 64) { "SIP target is too long." }
        require(!userPart.any { it.isWhitespace() }) { "SIP target cannot contain spaces." }
        return userPart
    }

    fun formatStatusDetail(registered: Boolean, detail: String, server: String, port: Int): String {
        val clean = detail.trim()
        if (registered) {
            return if (server.isNotBlank()) "Built-in SIP dialer registered ($server:$port)" else "Built-in SIP dialer registered"
        }
        return when {
            clean.isNotBlank() -> "Built-in SIP dialer: $clean"
            server.isNotBlank() -> "Built-in SIP dialer not registered ($server:$port)"
            else -> "Built-in SIP dialer not configured"
        }
    }
}

/**
 * Built-in custom SIP dialer engine for HTTPPhone.
 *
 * Uses the vendored pure-Kotlin RFC 3261 SIP + RTP stack wired directly to standard Android
 * AudioRecord (mic) and AudioTrack (earpiece / speakerphone) — no root or debugging tools required.
 */
object SipDialerEngine {
    private const val TAG = "HTTPPhoneSipDialer"
    private const val SAMPLE_RATE = 8000
    private const val FRAME_SAMPLES = 160 // 20 ms at 8 kHz PCM16

    private const val PREF_AUTO_ANSWER = "sip_auto_answer"
    private const val PREF_MANUAL = "sip_manual_override"
    private const val PREF_SERVER = "sip_server"
    private const val PREF_PORT = "sip_port"
    private const val PREF_USER = "sip_username"
    private const val PREF_PASS = "sip_password"
    private const val PREF_DOMAIN = "sip_domain"
    private const val PREF_AUTO_SERVER = "sip_auto_server"
    private const val PREF_AUTO_PORT = "sip_auto_port"
    private const val PREF_AUTO_USER = "sip_auto_username"
    private const val PREF_AUTO_PASS = "sip_auto_password"
    private const val PREF_AUTO_DOMAIN = "sip_auto_domain"

    private val lock = Any()
    private var appContext: Context? = null
    private var ua: SipUserAgent? = null
    private var activeAccountKey: String = ""
    private var activeAccount: SipDialerConfig.Account? = null
    private var activeCall: CallLeg? = null
    private var activeListener: CallLeg.Listener? = null
    private var audioBridge: VoiceAudioBridge? = null

    @Volatile private var registered = false
    @Volatile private var registrationDetail = "Not connected"
    @Volatile private var callState = "idle" // idle, ringing_in, dialing, ringing_out, connected
    @Volatile private var callDirection = ""
    @Volatile private var remoteParty = ""
    @Volatile private var callStartedAt = 0L
    @Volatile private var muted = false
    @Volatile private var speaker = false
    @Volatile private var lastError = ""

    private val sipLog = object : SipLog {
        override fun info(msg: String) { Log.i(TAG, msg) }
        override fun warn(msg: String, t: Throwable?) { Log.w(TAG, msg, t) }
    }

    /** Always "builtin": kept so existing UI/status payloads keep their "mode" field. */
    fun mode(@Suppress("UNUSED_PARAMETER") context: Context): String = SipDialerConfig.MODE_BUILTIN

    fun isAutoAnswer(context: Context): Boolean =
        PhoneSettings.prefs(context).getBoolean(PREF_AUTO_ANSWER, false)

    fun setAutoAnswer(context: Context, enabled: Boolean) {
        PhoneSettings.prefs(context).edit().putBoolean(PREF_AUTO_ANSWER, enabled).apply()
    }

    fun isRegistered(): Boolean = registered

    fun statusDetail(): String {
        val acct = activeAccount
        return SipDialerConfig.formatStatusDetail(
            registered = registered,
            detail = registrationDetail,
            server = acct?.server.orEmpty(),
            port = acct?.port ?: SipDialerConfig.DEFAULT_PORT,
        )
    }

    fun hasMicPermission(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** Called by SimSipBridgeSync on /v1/handset/pull with server-provisioned SIP credentials. */
    fun configureFromServer(
        context: Context,
        server: String,
        port: Int,
        username: String,
        password: String,
        domain: String,
    ) {
        val acct = runCatching {
            SipDialerConfig.validate(server, port, username, password, domain)
        }.getOrNull() ?: return
        val prefs = PhoneSettings.prefs(context)
        prefs.edit()
            .putString(PREF_AUTO_SERVER, acct.server)
            .putInt(PREF_AUTO_PORT, acct.port)
            .putString(PREF_AUTO_USER, acct.username)
            .putString(PREF_AUTO_PASS, acct.password)
            .putString(PREF_AUTO_DOMAIN, acct.domain)
            .apply()
        ensureStarted(context)
    }

    /** Developer manual SIP override (connect to any SIP server / PBX). */
    fun configureManual(
        context: Context,
        server: String,
        port: Int,
        username: String,
        password: String,
        domain: String,
    ) {
        val acct = SipDialerConfig.validate(server, port, username, password, domain)
        PhoneSettings.prefs(context).edit()
            .putBoolean(PREF_MANUAL, true)
            .putString(PREF_SERVER, acct.server)
            .putInt(PREF_PORT, acct.port)
            .putString(PREF_USER, acct.username)
            .putString(PREF_PASS, acct.password)
            .putString(PREF_DOMAIN, acct.domain)
            .apply()
        startAccount(context.applicationContext, acct, forceRestart = true)
    }

    fun clearManualOverride(context: Context) {
        PhoneSettings.prefs(context).edit()
            .putBoolean(PREF_MANUAL, false)
            .remove(PREF_SERVER)
            .remove(PREF_PORT)
            .remove(PREF_USER)
            .remove(PREF_PASS)
            .remove(PREF_DOMAIN)
            .apply()
        val resolved = resolveAccount(context)
        if (resolved != null) {
            startAccount(context.applicationContext, resolved, forceRestart = true)
        } else {
            stop()
        }
    }

    fun resolveAccount(context: Context): SipDialerConfig.Account? {
        val prefs = PhoneSettings.prefs(context)
        val manual = prefs.getBoolean(PREF_MANUAL, false)
        val server = prefs.getString(if (manual) PREF_SERVER else PREF_AUTO_SERVER, "").orEmpty()
        val port = prefs.getInt(if (manual) PREF_PORT else PREF_AUTO_PORT, SipDialerConfig.DEFAULT_PORT)
        val user = prefs.getString(if (manual) PREF_USER else PREF_AUTO_USER, "").orEmpty()
        val pass = prefs.getString(if (manual) PREF_PASS else PREF_AUTO_PASS, "").orEmpty()
        val domain = prefs.getString(if (manual) PREF_DOMAIN else PREF_AUTO_DOMAIN, server).orEmpty()
        return runCatching { SipDialerConfig.validate(server, port, user, pass, domain) }.getOrNull()
    }

    fun ensureStarted(context: Context, forceRestart: Boolean = false) {
        val acct = resolveAccount(context) ?: return
        startAccount(context.applicationContext, acct, forceRestart = forceRestart)
    }

    private fun startAccount(context: Context, acct: SipDialerConfig.Account, forceRestart: Boolean) {
        val key = listOf(acct.server, acct.port, acct.username, acct.password, acct.domain).joinToString("|")
        synchronized(lock) {
            appContext = context
            if (!forceRestart && ua != null && activeAccountKey == key) {
                return
            }
            stopLocked()
            activeAccountKey = key
            activeAccount = acct
            lastError = ""
            registered = false
            registrationDetail = "Registering with ${acct.server}:${acct.port}…"
            val config = SipConfig(
                account = SipAccount(
                    server = acct.server,
                    port = acct.port,
                    username = acct.username,
                    password = acct.password,
                    domain = acct.domain,
                    displayName = "HTTPPhone",
                ),
                userAgent = "HTTPPhone-SIP/1.0",
                acceptOnlyFromServer = false,
            )
            val agent = SipUserAgent(config, sipLog)
            agent.addStatusListener { _, status ->
                registered = status.ready
                registrationDetail = status.detail
            }
            agent.setIncomingCallHandler { leg ->
                handleIncoming(context, leg)
            }
            ua = agent
            agent.start()
        }
    }

    fun stop() {
        synchronized(lock) {
            stopLocked()
        }
    }

    private fun stopLocked() {
        clearCallLocked(hangup = true)
        val existing = ua
        ua = null
        activeAccountKey = ""
        registered = false
        registrationDetail = "Disconnected"
        if (existing != null) {
            Thread({ runCatching { existing.stop(1000) } }, "sip-ua-stop").apply { isDaemon = true }.start()
        }
    }

    fun dial(context: Context, rawTarget: String) {
        val target = SipDialerConfig.normalizeTarget(rawTarget)
        check(hasMicPermission(context)) { "Allow microphone permission first for two-way SIP audio." }
        synchronized(lock) {
            appContext = context.applicationContext
            val agent = ua ?: throw IllegalStateException("SIP dialer is not connected. Configure or reconnect SIP first.")
            check(activeCall == null) { "A SIP call is already in progress." }
            val acct = activeAccount ?: throw IllegalStateException("SIP account is not configured.")
            lastError = ""
            muted = false
            val leg = agent.dial(target, Party(acct.username, "HTTPPhone"))
            attachCallLocked(context.applicationContext, leg, "outbound", target)
        }
    }

    fun answer(context: Context) {
        check(hasMicPermission(context)) { "Allow microphone permission first to answer SIP calls." }
        synchronized(lock) {
            val leg = activeCall ?: throw IllegalStateException("No incoming SIP call to answer.")
            check(callState == "ringing_in") { "Call is not ringing." }
            lastError = ""
            leg.answer()
        }
    }

    fun hangup() {
        synchronized(lock) {
            clearCallLocked(hangup = true)
        }
    }

    fun setMuted(value: Boolean) {
        muted = value
        audioBridge?.setMuted(value)
    }

    fun setSpeaker(context: Context, value: Boolean) {
        speaker = value
        audioBridge?.setSpeaker(value)
        runCatching {
            val am = context.getSystemService(AudioManager::class.java)
            am?.isSpeakerphoneOn = value
        }
    }

    fun sendDtmf(digit: Char) {
        synchronized(lock) {
            activeCall?.sendDtmf(digit)
        }
    }

    private fun handleIncoming(context: Context, leg: CallLeg) {
        synchronized(lock) {
            if (activeCall != null) {
                runCatching { leg.hangup(HangupCause.BUSY) }
                return
            }
            val remote = leg.remote.number?.takeIf { it.isNotBlank() }
                ?: leg.remote.displayName?.takeIf { it.isNotBlank() }
                ?: leg.target?.takeIf { it.isNotBlank() }
                ?: "SIP Caller"
            lastError = ""
            muted = false
            attachCallLocked(context.applicationContext, leg, "inbound", remote)
            runCatching { leg.ring() }
            if (isAutoAnswer(context) && hasMicPermission(context)) {
                runCatching { leg.answer() }.onFailure { lastError = it.message ?: "Auto-answer failed" }
            }
        }
    }

    private fun attachCallLocked(context: Context, leg: CallLeg, direction: String, remote: String) {
        activeCall = leg
        callDirection = direction
        remoteParty = remote
        callStartedAt = 0L
        callState = if (direction == "inbound") "ringing_in" else "dialing"
        val listener = object : CallLeg.Listener {
            override fun onStateChanged(leg: CallLeg, state: LegState) {
                synchronized(lock) {
                    if (activeCall !== leg) return
                    when (state) {
                        LegState.PROCEEDING -> callState = if (direction == "inbound") "ringing_in" else "dialing"
                        LegState.RINGING -> callState = if (direction == "inbound") "ringing_in" else "ringing_out"
                        LegState.CONNECTED -> {
                            callState = "connected"
                            if (callStartedAt == 0L) callStartedAt = System.currentTimeMillis()
                            leg.media?.let { startAudioLocked(context, it) }
                        }
                        LegState.ENDED -> {
                            val cause = leg.endCause
                            if (cause != null && cause != HangupCause.NORMAL) {
                                lastError = "Call ended: ${cause.name.lowercase().replace('_', ' ')}"
                            }
                            clearCallLocked(hangup = false)
                        }
                        LegState.NEW -> Unit
                    }
                }
            }

            override fun onMediaChanged(leg: CallLeg, media: MediaPort?) {
                synchronized(lock) {
                    if (activeCall !== leg) return
                    if (media != null) {
                        startAudioLocked(context, media)
                    } else {
                        stopAudioLocked()
                    }
                }
            }
        }
        activeListener = listener
        leg.addListener(listener)
        if (leg.state == LegState.ENDED) {
            clearCallLocked(hangup = false)
        } else {
            leg.media?.let { startAudioLocked(context, it) }
        }
    }

    private fun startAudioLocked(context: Context, media: MediaPort) {
        stopAudioLocked()
        if (!hasMicPermission(context)) {
            lastError = "Microphone permission is required for call audio."
            return
        }
        val bridge = VoiceAudioBridge(context, media, muted, speaker)
        audioBridge = bridge
        bridge.start()
    }

    private fun stopAudioLocked() {
        audioBridge?.stop()
        audioBridge = null
    }

    private fun clearCallLocked(hangup: Boolean) {
        stopAudioLocked()
        val leg = activeCall
        val listener = activeListener
        activeCall = null
        activeListener = null
        if (leg != null) {
            if (listener != null) runCatching { leg.removeListener(listener) }
            if (hangup) runCatching { leg.hangup(HangupCause.NORMAL) }
        }
        callState = "idle"
        callDirection = ""
        remoteParty = ""
        callStartedAt = 0L
        muted = false
    }

    fun snapshotJson(context: Context): JSONObject {
        val prefs = PhoneSettings.prefs(context)
        val acct = resolveAccount(context)
        return JSONObject()
            .put("mode", mode(context))
            .put("configured", acct != null)
            .put("registered", registered)
            .put("detail", statusDetail())
            .put("server", acct?.server.orEmpty())
            .put("port", acct?.port ?: SipDialerConfig.DEFAULT_PORT)
            .put("username", acct?.username.orEmpty())
            .put("domain", acct?.domain.orEmpty())
            .put("manualOverride", prefs.getBoolean(PREF_MANUAL, false))
            .put("autoAnswer", isAutoAnswer(context))
            .put("callState", callState)
            .put("callDirection", callDirection)
            .put("remoteParty", remoteParty)
            .put("callStartedAt", callStartedAt)
            .put("muted", muted)
            .put("speaker", speaker)
            .put("micGranted", hasMicPermission(context))
            .put("lastError", lastError)
    }

    /** Full-duplex 8 kHz mono PCM16 bridge between Android mic/speaker and SIP RTP MediaPort. */
    private class VoiceAudioBridge(
        private val context: Context,
        private val media: MediaPort,
        initialMuted: Boolean,
        initialSpeaker: Boolean,
    ) {
        private val running = AtomicBoolean(false)
        @Volatile private var muted = initialMuted
        @Volatile private var speaker = initialSpeaker
        private var record: AudioRecord? = null
        private var track: AudioTrack? = null
        private var aec: AcousticEchoCanceler? = null
        private var ns: NoiseSuppressor? = null
        private var txThread: Thread? = null
        private var rxThread: Thread? = null
        private var previousAudioMode: Int = AudioManager.MODE_NORMAL
        private var previousSpeaker: Boolean = false

        fun setMuted(value: Boolean) { muted = value }

        fun setSpeaker(value: Boolean) {
            speaker = value
            runCatching {
                context.getSystemService(AudioManager::class.java)?.isSpeakerphoneOn = value
            }
        }

        fun start() {
            if (!running.compareAndSet(false, true)) return
            val audioManager = context.getSystemService(AudioManager::class.java)
            if (audioManager != null) {
                previousAudioMode = audioManager.mode
                previousSpeaker = audioManager.isSpeakerphoneOn
                runCatching {
                    audioManager.mode = AudioManager.MODE_IN_COMMUNICATION
                    audioManager.isSpeakerphoneOn = speaker
                }
            }
            val minRec = AudioRecord.getMinBufferSize(
                SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
            ).coerceAtLeast(FRAME_SAMPLES * 2 * 4)
            val minPlay = AudioTrack.getMinBufferSize(
                SAMPLE_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT,
            ).coerceAtLeast(FRAME_SAMPLES * 2 * 4)

            val rec = runCatching {
                AudioRecord(
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    minRec,
                )
            }.getOrNull()
            if (rec != null && rec.state == AudioRecord.STATE_INITIALIZED) {
                record = rec
                if (AcousticEchoCanceler.isAvailable()) {
                    aec = runCatching { AcousticEchoCanceler.create(rec.audioSessionId)?.apply { enabled = true } }.getOrNull()
                }
                if (NoiseSuppressor.isAvailable()) {
                    ns = runCatching { NoiseSuppressor.create(rec.audioSessionId)?.apply { enabled = true } }.getOrNull()
                }
                rec.startRecording()
            }

            val trk = runCatching {
                AudioTrack.Builder()
                    .setAudioAttributes(
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                            .build()
                    )
                    .setAudioFormat(
                        AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(SAMPLE_RATE)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .build()
                    )
                    .setBufferSizeInBytes(minPlay)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build()
            }.getOrNull()
            if (trk != null && trk.state == AudioTrack.STATE_INITIALIZED) {
                track = trk
                trk.play()
            }

            val silence = ShortArray(FRAME_SAMPLES)
            txThread = Thread({
                val buf = ShortArray(FRAME_SAMPLES)
                while (running.get()) {
                    val r = record
                    if (r == null) {
                        try { Thread.sleep(20) } catch (_: InterruptedException) { break }
                        continue
                    }
                    var filled = 0
                    while (filled < FRAME_SAMPLES && running.get()) {
                        val n = r.read(buf, filled, FRAME_SAMPLES - filled)
                        if (n <= 0) break
                        filled += n
                    }
                    if (!running.get()) break
                    if (filled < FRAME_SAMPLES && record != null) {
                        // Mic read failed or returned nothing: back off briefly instead of spinning the CPU.
                        try { Thread.sleep(20) } catch (_: InterruptedException) { break }
                    }
                    if (filled == FRAME_SAMPLES) {
                        runCatching { media.writeFrame(if (muted) silence else buf) }
                    }
                }
            }, "sip-audio-tx").apply { isDaemon = true; start() }

            rxThread = Thread({
                while (running.get()) {
                    val frame = runCatching { media.readFrame() }.getOrNull()
                    val t = track
                    if (frame != null && t != null && frame.isNotEmpty()) {
                        runCatching { t.write(frame, 0, frame.size) }
                    } else {
                        try { Thread.sleep(20) } catch (_: InterruptedException) { break }
                    }
                }
            }, "sip-audio-rx").apply { isDaemon = true; start() }
        }

        fun stop() {
            if (!running.compareAndSet(true, false)) return
            txThread?.interrupt()
            rxThread?.interrupt()
            runCatching { aec?.release() }; aec = null
            runCatching { ns?.release() }; ns = null
            runCatching { record?.stop() }
            runCatching { record?.release() }; record = null
            runCatching { track?.stop() }
            runCatching { track?.release() }; track = null
            runCatching {
                val audioManager = context.getSystemService(AudioManager::class.java)
                if (audioManager != null) {
                    audioManager.isSpeakerphoneOn = previousSpeaker
                    audioManager.mode = previousAudioMode
                }
            }
        }
    }
}
