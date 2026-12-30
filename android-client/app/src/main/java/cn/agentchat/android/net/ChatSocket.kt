package cn.agentchat.android.net

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit

enum class ConnState { DISCONNECTED, CONNECTING, CONNECTED, RECONNECTING }

/** OkHttp WebSocket 单例连接：收发 JSON 文本帧 + 指数退避重连（1s→2s→4s…上限 30s）。 */
class ChatSocket(
    private val onText: (String) -> Unit,
    private val onState: (ConnState) -> Unit,
    private val onOpened: () -> Unit,
    private val onError: (String) -> Unit = {},
) {
    private val client: OkHttpClient = OkHttpClient.Builder()
        .pingInterval(25, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .connectTimeout(10, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var socket: WebSocket? = null
    private var reconnectJob: Job? = null
    private var server: String = ""
    private var autoReconnect = true
    private var attempt = 0
    private var generation = 0L

    @Volatile
    private var connected = false

    /** 当前是否已建立可用连接（用于避免重复点击登录时无谓重连）。 */
    val isConnected: Boolean get() = connected

    @Volatile
    var lastError: String = ""
        private set

    val host: String get() = server

    /** 建立连接；[autoReconnect] 为 true 时断线自动重连，重连成功后由 [onOpened] 触发重新登录。 */
    fun connect(serverInput: String, autoReconnect: Boolean = true) {
        server = normalizeHost(serverInput)
        this.autoReconnect = autoReconnect
        reconnectJob?.cancel()
        attempt = 0
        lastError = ""
        connected = false
        onError("")
        open(++generation)
    }

    private fun open(gen: Long) {
        if (gen != generation) return
        onState(if (attempt == 0) ConnState.CONNECTING else ConnState.RECONNECTING)
        val request = Request.Builder().url("ws://$server/ws").build()
        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (gen != generation) {
                    webSocket.close(1000, "superseded")
                    return
                }
                attempt = 0
                lastError = ""
                connected = true
                onError("")
                onState(ConnState.CONNECTED)
                onOpened()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (gen == generation) onText(text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                connected = false
                lastError = "连接已关闭 ($code $reason)"
                onError(lastError)
                if (gen == generation) scheduleReconnect()
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                connected = false
                lastError = t.message ?: "连接失败"
                onError("连接失败：$lastError（目标 ws://$server/ws）")
                if (gen == generation) scheduleReconnect()
            }
        })
    }

    private fun scheduleReconnect() {
        socket = null
        if (!autoReconnect) {
            onState(ConnState.DISCONNECTED)
            return
        }
        val waitMs = minOf(1000L shl attempt.coerceAtMost(5), 30_000L)
        attempt++
        onState(ConnState.RECONNECTING)
        val gen = generation
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(waitMs)
            open(gen)
        }
    }

    fun send(text: String): Boolean = socket?.send(text) ?: false

    /** 主动断开（退出登录/修改服务器地址）。 */
    fun stop() {
        autoReconnect = false
        reconnectJob?.cancel()
        generation++
        connected = false
        socket?.close(1000, "client stop")
        socket = null
        onError("")
        onState(ConnState.DISCONNECTED)
    }

    companion object {
        /** "192.168.1.10" / "192.168.1.10:8765" / "http://host:8765" -> "host:8765"。 */
        fun normalizeHost(input: String): String {
            var s = input.trim()
                .removePrefix("ws://").removePrefix("wss://")
                .removePrefix("http://").removePrefix("https://")
                .trim('/')
            s = s.substringBefore("/")
            if (s.isNotEmpty() && !s.startsWith("[") && !s.contains(":")) s += ":8765"
            return s
        }

        fun httpBase(serverInput: String): String = "http://${normalizeHost(serverInput)}"
    }
}
