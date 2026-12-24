# HTTPPhone release (R8) rules.

# React Native modules are looked up by name / annotations; the React Native and Hermes consumer
# rules already keep them. Keep HTTPPhone's native module and Kotlin helpers intact.
-keep class com.httpphone.gateway.** { *; }

# Pure-Kotlin SIP + RTP stack (reflection-free, but keep public API used across module boundaries).
-keep class io.github.sparkcyf.voicesipagent.** { *; }

-dontwarn javax.annotation.**
-dontwarn org.bouncycastle.**
-dontwarn org.conscrypt.**
