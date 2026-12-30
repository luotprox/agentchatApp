package cn.agentchat.android.net

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import androidx.core.content.FileProvider
import cn.agentchat.android.protocol.ChatMsg
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.ResponseBody
import okio.BufferedSink
import okio.source
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

data class UploadInfo(
    val fileId: String,
    val fileName: String,
    val fileSize: Long,
    val fileType: String,
    val fileUrl: String,
    val mimeType: String,
    val frameId: Long = 0L,
)

/** HTTP 接口：POST /upload?from=<id>（multipart 字段名 file）与 GET /file/<file_id>。 */
class HttpApi(private val context: Context) {

    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .writeTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    suspend fun upload(server: String, myId: String, uri: Uri, name: String, mime: String): Result<UploadInfo> =
        withContext(Dispatchers.IO) {
            runCatching {
                val body = UriRequestBody(context, uri, mime.ifEmpty { "application/octet-stream" })
                uploadBody(server, myId, name, body)
            }
        }

    private fun uploadBody(server: String, myId: String, name: String, body: RequestBody): UploadInfo {
        val multipart = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("file", name, body)
            .build()
        val request = Request.Builder()
            .url("${ChatSocket.httpBase(server)}/upload?from=${Uri.encode(myId)}")
            .post(multipart)
            .build()
        client.newCall(request).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) error("HTTP ${resp.code}: $text")
            val o = JSONObject(text)
            if (!o.optBoolean("success", false)) error(o.optString("msg", "上传失败"))
            return UploadInfo(
                fileId = o.optString("file_id"),
                fileName = o.optString("file_name"),
                fileSize = o.optLong("file_size", 0L),
                fileType = o.optString("file_type", "file"),
                fileUrl = o.optString("file_url"),
                mimeType = o.optString("mime_type"),
            )
        }
    }

    /** 客户端本机抓屏帧上传：POST /screen/upload?from=&share_id=&width=&height=（独立表，不进聊天）。 */
    suspend fun uploadScreenFrame(
        server: String,
        myId: String,
        shareId: String,
        bytes: ByteArray,
        width: Int,
        height: Int,
    ): Result<UploadInfo> = withContext(Dispatchers.IO) {
        runCatching {
            val name = "screen_${System.currentTimeMillis()}.jpg"
            val body = bytes.toRequestBody("image/jpeg".toMediaTypeOrNull())
            val multipart = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart("file", name, body)
                .build()
            val url = "${ChatSocket.httpBase(server)}/screen/upload?from=${Uri.encode(myId)}" +
                "&share_id=${Uri.encode(shareId)}&width=$width&height=$height"
            val request = Request.Builder().url(url).post(multipart).build()
            client.newCall(request).execute().use { resp ->
                val text = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) error("HTTP ${resp.code}: $text")
                val o = JSONObject(text)
                if (!o.optBoolean("success", false)) error(o.optString("msg", "屏幕帧上传失败"))
                UploadInfo(
                    fileId = o.optString("file_id"),
                    fileName = o.optString("file_name"),
                    fileSize = o.optLong("file_size", 0L),
                    fileType = o.optString("file_type", "image"),
                    fileUrl = o.optString("file_url"),
                    mimeType = o.optString("mime_type", "image/jpeg"),
                    frameId = o.optLong("frame_id", 0L),
                )
            }
        }
    }

    /** 拼出可直接交给 Coil / OkHttp 的完整地址。 */
    fun fullFileUrl(server: String, m: ChatMsg): String {
        val path = m.fileUrl.ifEmpty { if (m.fileId.isNotEmpty()) "/file/${m.fileId}" else "" }
        return if (path.isEmpty()) "" else ChatSocket.httpBase(server) + path
    }

    /** 下载到 app 私有外部目录（无需存储权限），返回可用于 ACTION_VIEW 的文件。 */
    suspend fun download(server: String, m: ChatMsg): Result<File> = withContext(Dispatchers.IO) {
        runCatching {
            val url = fullFileUrl(server, m)
            require(url.isNotEmpty()) { "文件地址为空" }
            val dir = File(context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "agentchat")
                .apply { mkdirs() }
            val safe = m.displayName.replace(Regex("[/\\\\:*?\"<>|]"), "_").ifEmpty { "file" }
            val out = File(dir, "${m.fileId}_$safe")
            val request = Request.Builder().url(url).get().build()
            client.newCall(request).execute().use { resp ->
                if (!resp.isSuccessful) error("HTTP ${resp.code}")
                val body: ResponseBody = resp.body ?: error("空响应")
                body.byteStream().use { input -> out.outputStream().use { input.copyTo(it) } }
            }
            out
        }
    }

    /** 用 FileProvider 交给系统应用打开。 */
    fun openFile(file: File, mime: String) {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, mime.ifEmpty { "*/*" })
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { context.startActivity(intent) }
    }

    private class UriRequestBody(
        private val context: Context,
        private val uri: Uri,
        private val mime: String,
    ) : RequestBody() {
        override fun contentType() = mime.toMediaTypeOrNull()

        override fun contentLength(): Long = try {
            context.contentResolver.openAssetFileDescriptor(uri, "r")?.use { it.length } ?: -1L
        } catch (e: Exception) {
            -1L
        }

        override fun writeTo(sink: BufferedSink) {
            val input = context.contentResolver.openInputStream(uri) ?: error("无法读取文件")
            input.use { it.source().use { src -> sink.writeAll(src) } }
        }
    }
}
