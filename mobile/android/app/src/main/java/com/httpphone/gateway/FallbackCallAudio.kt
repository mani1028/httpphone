package com.httpphone.gateway

import android.content.Context
import android.media.AudioManager
import android.os.Build

/** Cuts local earpiece/speaker during fallback relay calls (portal relay fallback). Restores on end. */
object FallbackCallAudio {
    @Volatile private var active = false
  private var previousMode = AudioManager.MODE_NORMAL
    private var speakerWasOn = false
    private var voiceMuted = false

    fun begin(context: Context) {
        val audio = context.getSystemService(AudioManager::class.java) ?: return
        synchronized(this) {
            if (active) return
            active = true
            previousMode = audio.mode
            speakerWasOn = audio.isSpeakerphoneOn
            voiceMuted = audio.isStreamMute(AudioManager.STREAM_VOICE_CALL)
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            audio.isSpeakerphoneOn = false
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                audio.adjustStreamVolume(AudioManager.STREAM_VOICE_CALL, AudioManager.ADJUST_MUTE, 0)
            }
        }
    }

    fun end(context: Context) {
        val audio = context.getSystemService(AudioManager::class.java) ?: return
        synchronized(this) {
            if (!active) return
            active = false
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !voiceMuted) {
                audio.adjustStreamVolume(AudioManager.STREAM_VOICE_CALL, AudioManager.ADJUST_UNMUTE, 0)
            }
            audio.isSpeakerphoneOn = speakerWasOn
            audio.mode = previousMode
        }
    }
}