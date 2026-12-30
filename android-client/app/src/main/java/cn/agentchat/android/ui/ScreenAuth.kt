package cn.agentchat.android.ui

import android.app.KeyguardManager
import android.content.Context
import android.content.Intent

/**
 * 实时屏幕共享的系统锁屏口令鉴权（Android）。
 *
 * 关键点：
 *  - 不在 APP 内保存任何密码常量，也不读取/缓存系统口令；
 *  - 直接调起系统 Keyguard 凭证确认界面，由 Android 用「当前系统锁屏密码/PIN/图案」
 *    实时校验；用户改了系统锁屏密码，本入口要求的口令立即跟着改；
 *  - 只有系统返回 RESULT_OK 才允许开启 MediaProjection 与 screen_start。
 */
object ScreenAuth {

    /** 设备是否设置了锁屏凭证；未设置时必须先去系统设置开启，否则拒绝共享。 */
    fun isDeviceSecure(context: Context): Boolean {
        val km = context.getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager
        return km?.isDeviceSecure == true
    }

    /** 创建系统凭证确认 Intent；null 表示设备未设锁屏密码或系统不支持。 */
    fun createConfirmIntent(context: Context): Intent? {
        if (!isDeviceSecure(context)) return null
        val km = context.getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager ?: return null
        return runCatching {
            @Suppress("DEPRECATION")
            km.createConfirmDeviceCredentialIntent(
                "实时屏幕共享授权",
                "请输入当前系统锁屏密码以开启实时截图；密码随系统锁屏密码同步变化",
            )
        }.getOrNull()
    }
}
