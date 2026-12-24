package com.httpphone.gateway

import android.view.accessibility.AccessibilityNodeInfo

/**
 * Pure helpers for deciding whether WhatsApp accepted a send on screen.
 * Kept separate so JVM unit tests can cover the string rules without a device.
 */
internal object WhatsAppSendHeuristics {

    const val COMPOSE_VIEW_IDS = "com.whatsapp:id/entry,com.whatsapp:id/input_text,com.whatsapp:id/entry_edit_text"
    private val composeIds = COMPOSE_VIEW_IDS.split(',')

    fun normalizeMessage(text: CharSequence?): String =
        text?.toString()?.trim()?.replace(Regex("\\s+"), " ").orEmpty()

    /** True when the compose box still holds the full message we are about to send. */
    fun composeShowsPendingMessage(composeText: CharSequence?, expected: String): Boolean {
        val normalized = normalizeMessage(composeText)
        if (normalized.isEmpty()) return false
        val target = normalizeMessage(expected)
        return normalized == target || normalized.endsWith(target) || target.endsWith(normalized)
    }

    /** True when the compose box no longer holds the outgoing message (empty or different text). */
    fun composeCleared(composeText: CharSequence?, expected: String): Boolean {
        val normalized = normalizeMessage(composeText)
        if (normalized.isEmpty()) return true
        return !composeShowsPendingMessage(normalized, expected)
    }

    fun findCompose(root: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        for (id in composeIds) {
            val node = root.findAccessibilityNodeInfosByViewId(id)
                .firstOrNull { it.isEditable && it.isVisibleToUser }
            if (node != null) return node
        }
        return findEditable(root)
    }

    /** After Send, WhatsApp often removes the compose field or shows the message in the thread. */
    fun sendLooksConfirmed(root: AccessibilityNodeInfo, expected: String, clickedSend: Boolean): Boolean {
        if (!clickedSend) return false
        val compose = findCompose(root)
        if (compose == null) {
            return !rootStillShowsPendingCompose(root, expected)
        }
        if (composeCleared(compose.text, expected)) return true
        return outgoingBubbleVisible(root, expected)
    }

    private fun rootStillShowsPendingCompose(root: AccessibilityNodeInfo, expected: String): Boolean {
        val target = normalizeMessage(expected)
        if (target.isEmpty()) return false
        return findNode(root) { node ->
            node.isEditable && composeShowsPendingMessage(node.text, target)
        } != null
    }

    private fun outgoingBubbleVisible(root: AccessibilityNodeInfo, expected: String): Boolean {
        val snippet = normalizeMessage(expected).take(48)
        if (snippet.length < 4) return false
        val bubbleIds = listOf(
            "com.whatsapp:id/message_text",
            "com.whatsapp:id/conversation_text_row",
            "com.whatsapp:id/text_view",
        )
        for (id in bubbleIds) {
            for (node in root.findAccessibilityNodeInfosByViewId(id)) {
                val text = normalizeMessage(node.text)
                if (text.isNotEmpty() && (text == snippet || text.contains(snippet) || snippet.contains(text))) {
                    return true
                }
            }
        }
        return false
    }

    private fun findEditable(root: AccessibilityNodeInfo): AccessibilityNodeInfo? =
        findNode(root) { it.isEditable && it.isVisibleToUser }

    private fun findNode(root: AccessibilityNodeInfo, match: (AccessibilityNodeInfo) -> Boolean): AccessibilityNodeInfo? {
        if (match(root)) return root
        for (index in 0 until root.childCount) {
            val child = root.getChild(index) ?: continue
            findNode(child, match)?.let { return it }
        }
        return null
    }
}