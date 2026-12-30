package cn.agentchat.android.screen

/**
 * 屏幕连拍与 ViewModel 之间的进程内桥。
 *
 * 开启前必须通过 [cn.agentchat.android.ui.ScreenAuth] 的系统锁屏凭证校验；
 * 每帧走 POST /screen/upload 落独立 screen_frames 表（30 天后自动清理），
 * 由服务端广播 screen_frame，不计入普通聊天记录与未读。
 */
object ScreenShareController {
    const val ACTION_START = "cn.agentchat.android.screen.START"
    const val ACTION_STOP = "cn.agentchat.android.screen.STOP"
    const val EXTRA_RESULT_CODE = "result_code"
    const val EXTRA_RESULT_DATA = "result_data"
    const val EXTRA_INTERVAL_MS = "interval_ms"

    /** 每帧 JPEG 字节与缩放后宽高；由 ChatViewModel 注册。 */
    @Volatile
    var onFrame: ((ByteArray, Int, Int) -> Unit)? = null

    /** 服务因授权失效/被系统回收而结束时回调。 */
    @Volatile
    var onStopped: (() -> Unit)? = null

    @Volatile
    var sharing: Boolean = false

    fun reset() {
        onFrame = null
        onStopped = null
        sharing = false
    }
}
