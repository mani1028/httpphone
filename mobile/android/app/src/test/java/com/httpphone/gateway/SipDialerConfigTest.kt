package com.httpphone.gateway

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SipDialerConfigTest {
    @Test
    fun normalizeModeDefaultsToBuiltin() {
        assertEquals(SipDialerConfig.MODE_BUILTIN, SipDialerConfig.normalizeMode(null))
        assertEquals(SipDialerConfig.MODE_BUILTIN, SipDialerConfig.normalizeMode(""))
        assertEquals(SipDialerConfig.MODE_BUILTIN, SipDialerConfig.normalizeMode("builtin"))
        assertEquals(SipDialerConfig.MODE_BUILTIN, SipDialerConfig.normalizeMode("SHIZUKU"))
    }

    @Test
    fun validateTrimsAndDefaultsDomain() {
        val acct = SipDialerConfig.validate(" 192.168.1.10 ", 5060, " httpphone-sim ", "secret-pass-1234", "")
        assertEquals("192.168.1.10", acct.server)
        assertEquals(5060, acct.port)
        assertEquals("httpphone-sim", acct.username)
        assertEquals("192.168.1.10", acct.domain)
    }

    @Test(expected = IllegalArgumentException::class)
    fun validateRejectsInvalidPort() {
        SipDialerConfig.validate("192.168.1.10", 0, "httpphone-sim", "secret", "")
    }

    @Test
    fun normalizeTargetStripsSipSchemeAndDomain() {
        assertEquals("*43", SipDialerConfig.normalizeTarget(" *43 "))
        assertEquals("echo", SipDialerConfig.normalizeTarget("sip:echo@192.168.1.10"))
        assertEquals("+14155550100", SipDialerConfig.normalizeTarget("+14155550100"))
    }

    @Test
    fun formatStatusDetailExplainsState() {
        val ok = SipDialerConfig.formatStatusDetail(true, "registered", "192.168.1.10", 5060)
        assertTrue(ok.contains("Built-in SIP dialer registered"))
        assertTrue(ok.contains("192.168.1.10:5060"))
        val off = SipDialerConfig.formatStatusDetail(false, "timeout", "192.168.1.10", 5060)
        assertTrue(off.contains("timeout"))
    }
}
