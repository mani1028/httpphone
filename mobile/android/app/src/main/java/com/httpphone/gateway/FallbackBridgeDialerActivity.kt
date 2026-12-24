package com.httpphone.gateway

import android.app.Activity
import android.content.pm.PackageManager
import android.Manifest
import android.net.Uri
import android.os.Bundle
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient

/** Portal fallback bridge dialer — web fallback when the built-in SIP dialer is not used. */
class FallbackBridgeDialerActivity : Activity() {
    private var browser: WebView? = null
    private var pending: PermissionRequest? = null

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val origin = Uri.parse(PhoneSettings.prefs(this).getString("server", "") ?: "")
        if (!WorkspaceOrigin.allows(origin)) {
            finish()
            return
        }
        val defaultPort = if (origin.scheme == "https") 443 else 80
        fun trusted(uri: Uri) = WorkspaceOrigin.allows(uri) && uri.scheme == origin.scheme && uri.host == origin.host &&
            (if (uri.port < 0) defaultPort else uri.port) == (if (origin.port < 0) defaultPort else origin.port)
        val view = WebView(this)
        browser = view
        view.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mediaPlaybackRequiresUserGesture = false
        }
        view.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = !trusted(request.url)
        }
        view.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) {
                if (!trusted(request.origin) || PermissionRequest.RESOURCE_AUDIO_CAPTURE !in request.resources || pending != null) {
                    request.deny()
                } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                } else {
                    pending = request
                    requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
                }
            }

            override fun onPermissionRequestCanceled(request: PermissionRequest) {
                if (pending === request) pending = null
            }
        }
        setContentView(view)
        view.loadUrl(origin.toString().trimEnd('/') + "/#fallback-bridge-dialer")
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        val request = pending ?: return
        pending = null
        if (code == 1 && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
        } else {
            request.deny()
        }
    }

    override fun onDestroy() {
        pending?.deny()
        browser?.let { (it.parent as? android.view.ViewGroup)?.removeView(it); it.destroy() }
        super.onDestroy()
    }
}