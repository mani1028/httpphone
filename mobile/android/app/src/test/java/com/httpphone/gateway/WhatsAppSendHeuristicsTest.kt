package com.httpphone.gateway

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WhatsAppSendHeuristicsTest {

    @Test
    fun composeClearedWhenEmptyOrWhitespace() {
        assertTrue(WhatsAppSendHeuristics.composeCleared("", "hello"))
        assertTrue(WhatsAppSendHeuristics.composeCleared("   ", "hello"))
        assertTrue(WhatsAppSendHeuristics.composeCleared(null, "hello"))
    }

    @Test
    fun composeNotClearedWhilePrefilledMessageMatches() {
        assertFalse(WhatsAppSendHeuristics.composeCleared("hello", "hello"))
        assertFalse(WhatsAppSendHeuristics.composeCleared("  hello  ", "hello"))
        assertFalse(WhatsAppSendHeuristics.composeCleared("hello\nworld", "hello world"))
    }

    @Test
    fun composeClearedWhenTextChanged() {
        assertTrue(WhatsAppSendHeuristics.composeCleared("something else", "hello"))
    }

    @Test
    fun pendingMessageMatchesWithNormalization() {
        assertTrue(WhatsAppSendHeuristics.composeShowsPendingMessage("  hi  ", "hi"))
        assertTrue(WhatsAppSendHeuristics.composeShowsPendingMessage("line one\nline two", "line one line two"))
    }
}