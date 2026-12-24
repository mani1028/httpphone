package com.httpphone.gateway

import android.net.Uri
/** Trusted workspace base URL for WebViews and dialers (debug LAN + local loopback). */
object WorkspaceOrigin {
    private val PRIVATE_LAN = Regex("""^(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(:\d+)?$""")

    fun allows(origin: Uri): Boolean {
        if (origin.host.isNullOrBlank() || origin.userInfo != null) return false
        if (origin.scheme == "https") return true
        if (!BuildConfig.DEBUG || origin.scheme != "http") return false
        val authority = origin.encodedAuthority.orEmpty()
        if (authority.matches(Regex("""127\.0\.0\.1(:[0-9]+)?"""))) return true
        val host = origin.host ?: return false
        if (PRIVATE_LAN.matches(authority)) return true
        return BuildConfig.TRUSTED_HTTP_HOSTS.split(',')
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .any { it == host }
    }
}