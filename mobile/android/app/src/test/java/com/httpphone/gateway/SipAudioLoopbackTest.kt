package com.httpphone.gateway

import io.github.sparkcyf.voicesipagent.sip.SipAccount
import io.github.sparkcyf.voicesipagent.sip.SipConfig
import io.github.sparkcyf.voicesipagent.sip.SipLog
import io.github.sparkcyf.voicesipagent.sip.SipUserAgent
import io.github.sparkcyf.voicesipagent.voice.CallLeg
import io.github.sparkcyf.voicesipagent.voice.HangupCause
import io.github.sparkcyf.voicesipagent.voice.LegState
import io.github.sparkcyf.voicesipagent.voice.MediaPort
import io.github.sparkcyf.voicesipagent.voice.Party
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketTimeoutException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * End-to-end SIP + RTP two-way audio loopback test on localhost UDP.
 *
 * Verifies:
 *  1. SIP REGISTER succeeds against a real UDP SIP server.
 *  2. Wire SIP User-Agent and SDP session name carry HTTPPhone branding (no third-party names).
 *  3. Outbound SIP INVITE negotiates G.711 PCMU RTP and connects.
 *  4. Two-way 8 kHz PCM16 audio (440 Hz tone) round-trips through RTP echo and arrives intact.
 *  5. DTMF send and SIP BYE teardown succeed cleanly.
 */
class SipAudioLoopbackTest {
    @Test
    fun endToEndSipRegisterInviteAndTwoWayRtpAudioEcho() {
        val sipServerSock = DatagramSocket(0, InetAddress.getByName("127.0.0.1")).apply { soTimeout = 100 }
        val rtpEchoSock = DatagramSocket(0, InetAddress.getByName("127.0.0.1")).apply { soTimeout = 100 }
        val running = AtomicBoolean(true)
        val sawRegister = AtomicBoolean(false)
        val sawInvite = AtomicBoolean(false)
        val sawBye = AtomicBoolean(false)
        val echoedRtpPackets = AtomicInteger(0)
        val capturedSipWire = StringBuilder()

        val rtpThread = Thread({
            val buf = ByteArray(2048)
            while (running.get()) {
                try {
                    val pkt = DatagramPacket(buf, buf.size)
                    rtpEchoSock.receive(pkt)
                    if (pkt.length >= 12) {
                        val copy = pkt.data.copyOf(pkt.length)
                        rtpEchoSock.send(DatagramPacket(copy, copy.size, pkt.address, pkt.port))
                        echoedRtpPackets.incrementAndGet()
                    }
                } catch (_: SocketTimeoutException) {
                } catch (_: Exception) {
                    if (running.get()) break
                }
            }
        }, "test-rtp-echo").apply { isDaemon = true; start() }

        val sipThread = Thread({
            val buf = ByteArray(8192)
            while (running.get()) {
                try {
                    val pkt = DatagramPacket(buf, buf.size)
                    sipServerSock.receive(pkt)
                    val msg = String(pkt.data, 0, pkt.length, Charsets.UTF_8)
                    capturedSipWire.append(msg).append("\n---\n")
                    val lines = msg.split("\r\n")
                    val reqLine = lines.firstOrNull().orEmpty()
                    fun header(name: String): String =
                        lines.firstOrNull { it.startsWith("$name:", ignoreCase = true) }
                            ?.substringAfter(":")?.trim().orEmpty()
                    val via = header("Via")
                    val from = header("From")
                    val to = header("To").let { if (it.contains(";tag=")) it else "$it;tag=hp-test-srv" }
                    val callId = header("Call-ID")
                    val cseq = header("CSeq")

                    val response = when {
                        reqLine.startsWith("REGISTER ") -> {
                            sawRegister.set(true)
                            "SIP/2.0 200 OK\r\n" +
                                "Via: $via\r\nFrom: $from\r\nTo: $to\r\nCall-ID: $callId\r\nCSeq: $cseq\r\n" +
                                "Contact: <sip:httpphone-sim@127.0.0.1:${pkt.port}>;expires=120\r\n" +
                                "Content-Length: 0\r\n\r\n"
                        }
                        reqLine.startsWith("INVITE ") -> {
                            sawInvite.set(true)
                            val sdp = "v=0\r\n" +
                                "o=- 100 1 IN IP4 127.0.0.1\r\n" +
                                "s=HTTPPhone-Test\r\n" +
                                "c=IN IP4 127.0.0.1\r\n" +
                                "t=0 0\r\n" +
                                "m=audio ${rtpEchoSock.localPort} RTP/AVP 0 101\r\n" +
                                "a=rtpmap:0 PCMU/8000\r\n" +
                                "a=rtpmap:101 telephone-event/8000\r\n" +
                                "a=sendrecv\r\n"
                            val sdpBytes = sdp.toByteArray(Charsets.UTF_8)
                            "SIP/2.0 200 OK\r\n" +
                                "Via: $via\r\nFrom: $from\r\nTo: $to\r\nCall-ID: $callId\r\nCSeq: $cseq\r\n" +
                                "Contact: <sip:echo@127.0.0.1:${sipServerSock.localPort}>\r\n" +
                                "Content-Type: application/sdp\r\n" +
                                "Content-Length: ${sdpBytes.size}\r\n\r\n" +
                                sdp
                        }
                        reqLine.startsWith("BYE ") -> {
                            sawBye.set(true)
                            "SIP/2.0 200 OK\r\n" +
                                "Via: $via\r\nFrom: $from\r\nTo: $to\r\nCall-ID: $callId\r\nCSeq: $cseq\r\n" +
                                "Content-Length: 0\r\n\r\n"
                        }
                        else -> null
                    }
                    if (response != null) {
                        val bytes = response.toByteArray(Charsets.UTF_8)
                        sipServerSock.send(DatagramPacket(bytes, bytes.size, pkt.address, pkt.port))
                    }
                } catch (_: SocketTimeoutException) {
                } catch (_: Exception) {
                    if (running.get()) break
                }
            }
        }, "test-sip-uas").apply { isDaemon = true; start() }

        val regLatch = CountDownLatch(1)
        val connectedLatch = CountDownLatch(1)
        val endedLatch = CountDownLatch(1)
        val mediaRef = AtomicReference<MediaPort?>(null)

        val ua = SipUserAgent(
            config = SipConfig(
                account = SipAccount(
                    server = "127.0.0.1",
                    port = sipServerSock.localPort,
                    username = "httpphone-sim",
                    password = "test-sip-password-1234",
                    domain = "127.0.0.1",
                    displayName = "HTTPPhone",
                ),
                userAgent = "HTTPPhone-SIP/1.0",
                acceptOnlyFromServer = false,
            ),
            log = object : SipLog {
                override fun info(msg: String) {}
                override fun warn(msg: String, t: Throwable?) {}
            },
        )
        try {
            ua.addStatusListener { _, status ->
                if (status.ready) regLatch.countDown()
            }
            ua.start()
            assertTrue("SIP REGISTER did not complete in time", regLatch.await(5, TimeUnit.SECONDS))
            assertTrue("Server should have received REGISTER", sawRegister.get())

            val leg = ua.dial("echo", Party("httpphone-sim", "HTTPPhone"))
            leg.addListener(object : CallLeg.Listener {
                override fun onStateChanged(leg: CallLeg, state: LegState) {
                    if (state == LegState.CONNECTED) {
                        leg.media?.let { mediaRef.set(it) }
                        connectedLatch.countDown()
                    } else if (state == LegState.ENDED) {
                        endedLatch.countDown()
                    }
                }

                override fun onMediaChanged(leg: CallLeg, media: MediaPort?) {
                    if (media != null) mediaRef.set(media)
                }
            })

            assertTrue("SIP INVITE did not connect in time", connectedLatch.await(5, TimeUnit.SECONDS))
            assertTrue("Server should have received INVITE", sawInvite.get())
            val media = mediaRef.get() ?: leg.media
            assertNotNull("Connected SIP call must expose a MediaPort", media)

            // Stream 35 frames (700 ms) of a 440 Hz PCM16 sine wave and collect echoed audio.
            val frameSize = 160
            var sampleIndex = 0
            var maxRms = 0.0
            var nonSilentFrames = 0
            for (i in 0 until 35) {
                val tx = ShortArray(frameSize) {
                    val v = sin(2.0 * PI * 440.0 * (sampleIndex++) / 8000.0) * 14000.0
                    v.toInt().toShort()
                }
                media!!.writeFrame(tx)
                Thread.sleep(20)
                val rx = media.readFrame()
                var sumSq = 0.0
                for (s in rx) sumSq += s.toDouble() * s.toDouble()
                val rms = sqrt(sumSq / rx.size)
                if (rms > maxRms) maxRms = rms
                if (rms > 1500.0) nonSilentFrames++
            }

            // Exercise RFC 2833 DTMF send on the live RTP session.
            leg.sendDtmf('5')
            Thread.sleep(40)

            assertTrue("Expected echoed RTP packets > 10, got ${echoedRtpPackets.get()}", echoedRtpPackets.get() > 10)
            assertTrue("Expected non-silent echoed PCM frames >= 5, got $nonSilentFrames (maxRms=$maxRms)", nonSilentFrames >= 5)
            assertTrue("Expected strong echoed 440 Hz RMS > 3000, got $maxRms", maxRms > 3000.0)

            leg.hangup(HangupCause.NORMAL)
            assertTrue("SIP BYE did not end call in time", endedLatch.await(5, TimeUnit.SECONDS))
            assertTrue("Server should have received BYE", sawBye.get())

            // Verify HTTPPhone wire branding — zero third-party names on the wire.
            val wire = capturedSipWire.toString()
            assertTrue("Wire SIP should include HTTPPhone-SIP/1.0 User-Agent", wire.contains("HTTPPhone-SIP/1.0"))
            assertTrue("Wire SDP should include s=HTTPPhone", wire.contains("s=HTTPPhone"))
            assertFalse("Wire SIP/SDP must not leak voice-sip-agent", wire.contains("voice-sip-agent", ignoreCase = true))
        } finally {
            running.set(false)
            runCatching { ua.stop(500) }
            runCatching { sipServerSock.close() }
            runCatching { rtpEchoSock.close() }
            sipThread.interrupt()
            rtpThread.interrupt()
        }
    }
}
