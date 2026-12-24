package com.httpphone.gateway

import android.app.Application
import com.facebook.react.PackageList
import com.facebook.react.ReactApplication
import com.facebook.react.ReactHost
import com.facebook.react.ReactNativeApplicationEntryPoint.loadReactNative
import com.facebook.react.defaults.DefaultReactHost.getDefaultReactHost

class MainApplication : Application(), ReactApplication {
    override val reactHost: ReactHost by lazy {
        getDefaultReactHost(context = applicationContext, packageList = PackageList(this).packages.apply {
            add(PhonePackage())
        }, useDevSupport = BuildConfig.DEBUG)
    }

    override fun onCreate() {
        super.onCreate()
        // Built-in SIP dialer: standard mic/earpiece audio, started by PhoneService when the gateway runs.
        loadReactNative(this)
    }
}
