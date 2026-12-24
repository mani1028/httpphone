package com.httpphone.gateway

import org.json.JSONObject

/** Apply server-provisioned SIP settings from /v1/handset/pull to the built-in SIP dialer. */
object SimSipBridgeSync {
    fun maybeApply(context: android.content.Context, response: JSONObject) {
        val bridge = response.optJSONObject("sim_sip_bridge") ?: return
        val server = bridge.optString("server")
        val username = bridge.optString("username")
        val password = bridge.optString("password")
        if (server.isBlank() || username.isBlank() || password.isEmpty()) return
        val port = bridge.optInt("port", 5060)
        val domain = bridge.optString("domain", server)
        SipDialerEngine.configureFromServer(
            context = context.applicationContext,
            server = server,
            port = port,
            username = username,
            password = password,
            domain = domain,
        )
    }
}
