package io.github.sparkcyf.voicesipagent.app

import android.content.Context
import android.content.Intent

/**
 * HTTPPhone entry: apply SIP bridge settings from the gateway, then start the foreground bridge service.
 * Uses pjsua2 (UDP by default) — no separate companion APK.
 */
object HttpphoneGatewayInit {
    fun applyConfig(
        context: Context,
        server: String,
        port: Int,
        username: String,
        password: String,
        domain: String,
        allowedPrefixes: String = "",
        muteEarpiece: Boolean = true,
    ) {
        val store = SettingsStore(context)
        val current = store.load()
        store.save(
            current.copy(
                takeover = true,
                muteEarpiece = muteEarpiece,
                server = server.trim(),
                port = if (port > 0) port else 5060,
                sipTransport = "udp",
                sipStack = SipStack.PJSUA2,
                username = username.trim(),
                password = password,
                domain = domain.trim().ifBlank { server.trim() },
                allowedPrefixes = allowedPrefixes,
            ),
        )
        GatewayRuntime.get(context).applySettings { store.load() }
        GatewayService.start(context)
    }
}