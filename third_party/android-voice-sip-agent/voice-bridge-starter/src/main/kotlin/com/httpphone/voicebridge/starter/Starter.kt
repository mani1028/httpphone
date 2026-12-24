package com.httpphone.voicebridge.starter

import android.content.Context
import android.os.Build
import android.os.UserManager
import android.system.ErrnoException
import android.system.Os
import android.util.Log
import com.httpphone.voicebridge.R
import java.io.BufferedReader
import java.io.ByteArrayInputStream
import java.io.DataInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.FileWriter
import java.io.IOException
import java.io.InputStreamReader
import java.io.PrintWriter
import java.util.zip.ZipFile

/**
 * Bundled Shizuku server bootstrap (adapted from Shizuku Manager v13.5.4, Apache-2.0).
 * Uses [libshizuku.so] packaged in this APK; no separate manager install.
 */
object Starter {
    private const val TAG = "VoiceBridgeStarter"
    private var commandInternal = arrayOfNulls<String>(2)

    val dataCommand: String get() = commandInternal[0]!!
    val sdcardCommand: String get() = commandInternal[1]!!

    fun writeSdcardFiles(context: Context) {
        if (commandInternal[1] != null) return
        val um = context.getSystemService(UserManager::class.java)!!
        if (Build.VERSION.SDK_INT >= 24 && !um.isUserUnlocked) {
            throw IllegalStateException("User is locked")
        }
        val filesDir = context.getExternalFilesDir(null) ?: throw IOException("getExternalFilesDir() null")
        val dir = filesDir.parentFile ?: throw IOException("parentFile null")
        val starter = copyStarter(context, File(dir, "starter"))
        val sh = writeScript(context, File(dir, "start.sh"), starter)
        commandInternal[1] = "sh $sh"
        Log.d(TAG, commandInternal[1]!!)
    }

    fun writeDataFiles(context: Context, permission: Boolean = false) {
        if (commandInternal[0] != null && !permission) return
        val dir = context.createDeviceProtectedStorageContext().filesDir?.parentFile ?: return
        if (permission) {
            try {
                Os.chmod(dir.absolutePath, 457)
            } catch (e: ErrnoException) {
                Log.w(TAG, "chmod", e)
            }
        }
        try {
            val starter = copyStarter(context, File(dir, "starter"))
            val sh = writeScript(context, File(dir, "start.sh"), starter)
            commandInternal[0] = "sh $sh --apk=${context.applicationInfo.sourceDir}"
            Log.d(TAG, commandInternal[0]!!)
            if (permission) {
                try {
                    Os.chmod(starter, 420)
                    Os.chmod(sh, 420)
                } catch (e: ErrnoException) {
                    Log.w(TAG, "chmod files", e)
                }
            }
        } catch (e: IOException) {
            Log.e(TAG, "writeDataFiles", e)
        }
    }

    private fun copyStarter(context: Context, out: File): String {
        val so = "lib/${Build.SUPPORTED_ABIS[0]}/libshizuku.so"
        FileOutputStream(out).use { fos ->
            ZipFile(context.applicationInfo.sourceDir).use { apk ->
                val entries = apk.entries()
                while (entries.hasMoreElements()) {
                    val entry = entries.nextElement() ?: break
                    if (entry.name != so) continue
                    val buf = ByteArray(entry.size.toInt())
                    DataInputStream(apk.getInputStream(entry)).use { it.readFully(buf) }
                    fos.write(buf)
                    break
                }
            }
        }
        return out.absolutePath
    }

    private fun writeScript(context: Context, out: File, starterPath: String): String {
        if (!out.exists()) out.createNewFile()
        BufferedReader(InputStreamReader(context.resources.openRawResource(R.raw.start))).use { input ->
            PrintWriter(FileWriter(out)).use { output ->
                var line: String?
                while (input.readLine().also { line = it } != null) {
                    output.println(line!!.replace("%%%STARTER_PATH%%%", starterPath))
                }
            }
        }
        return out.absolutePath
    }
}