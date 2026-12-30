package cn.agentchat.android.screen

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.pm.ServiceInfo
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.ByteArrayOutputStream

/**
 * 屏幕连拍前台服务。
 *
 * Android 14(API 34)+ 要求 MediaProjection 必须在声明了 mediaProjection 类型的
 * 前台服务中启动，故抓帧循环放在这里，帧通过 ScreenShareController 交给 ViewModel 上传。
 */
class ScreenShareService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null
    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var reader: ImageReader? = null
    private var width = 0
    private var height = 0
    private var callback: MediaProjection.Callback? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ScreenShareController.ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (ScreenShareController.sharing) return START_NOT_STICKY

        startAsForeground()

        val resultCode = intent?.getIntExtra(ScreenShareController.EXTRA_RESULT_CODE, 0) ?: 0
        val data = intent?.getParcelableExtra<Intent>(ScreenShareController.EXTRA_RESULT_DATA)
        val intervalMs = intent?.getLongExtra(ScreenShareController.EXTRA_INTERVAL_MS, 1000L) ?: 1000L
        if (resultCode != 0 && data != null) {
            startCapture(resultCode, data, intervalMs.coerceIn(500L, 5000L))
        } else {
            stopSelf()
        }
        return START_NOT_STICKY
    }

    private fun startAsForeground() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(CHANNEL_ID, "屏幕共享", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
        val notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(cn.agentchat.android.R.drawable.ic_screen_share)
            .setContentTitle("AgentChat 本机画面抓拍中")
            .setContentText("正在低帧率连拍并上传独立截图通道")
            .setOngoing(true)
            .build()
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
        } else {
            0
        }
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, type)
    }

    private fun startCapture(resultCode: Int, data: Intent, intervalMs: Long) {
        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val mp = try {
            mgr.getMediaProjection(resultCode, data)
        } catch (e: Exception) {
            ScreenShareController.onStopped?.invoke()
            stopSelf()
            return
        }
        projection = mp

        // API 34+ 要求注册 Callback 后才能 createVirtualDisplay
        val cb = object : MediaProjection.Callback() {
            override fun onStop() {
                stopSelf()
            }
        }
        callback = cb
        mp.registerCallback(cb, null)

        val metrics = resources.displayMetrics
        val screenW = metrics.widthPixels
        val screenH = metrics.heightPixels
        // 缩到 720 宽以控制单帧体积（约 100~300 KB）
        val scale = minOf(1f, 720f / screenW.coerceAtLeast(1))
        width = (screenW * scale).toInt().coerceAtLeast(2)
        height = (screenH * scale).toInt().coerceAtLeast(2)

        val ir = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        reader = ir
        virtualDisplay = try {
            mp.createVirtualDisplay(
                "agentchat-screen", width, height, metrics.densityDpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, ir.surface, null, null,
            )
        } catch (e: Exception) {
            ScreenShareController.onStopped?.invoke()
            stopSelf()
            return
        }

        ScreenShareController.sharing = true
        job = scope.launch {
            while (isActive) {
                delay(intervalMs)
                val bytes = try {
                    captureFrame()
                } catch (e: Exception) {
                    null
                }
                if (bytes != null && bytes.isNotEmpty()) {
                    ScreenShareController.onFrame?.invoke(bytes, width, height)
                }
            }
        }
    }

    private fun captureFrame(): ByteArray? {
        val image = reader?.acquireLatestImage() ?: return null
        try {
            val plane = image.planes[0]
            val buffer = plane.buffer
            val pixelStride = plane.pixelStride.coerceAtLeast(1)
            val rowStride = plane.rowStride
            val rowPadding = (rowStride - pixelStride * width).coerceAtLeast(0)
            val paddedWidth = width + rowPadding / pixelStride
            buffer.rewind()
            val padded = Bitmap.createBitmap(paddedWidth, height, Bitmap.Config.ARGB_8888)
            padded.copyPixelsFromBuffer(buffer)
            val cropped = Bitmap.createBitmap(padded, 0, 0, width, height)
            val out = ByteArrayOutputStream()
            cropped.compress(Bitmap.CompressFormat.JPEG, 60, out)
            padded.recycle()
            cropped.recycle()
            return out.toByteArray()
        } finally {
            image.close()
        }
    }

    override fun onDestroy() {
        job?.cancel()
        job = null
        try { virtualDisplay?.release() } catch (e: Exception) { /* ignore */ }
        try { reader?.close() } catch (e: Exception) { /* ignore */ }
        try { callback?.let { projection?.unregisterCallback(it) } } catch (e: Exception) { /* ignore */ }
        try { projection?.stop() } catch (e: Exception) { /* ignore */ }
        virtualDisplay = null
        reader = null
        projection = null
        callback = null
        ScreenShareController.sharing = false
        ScreenShareController.onStopped?.invoke()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL_ID = "agentchat_screen_share"
        private const val NOTIFICATION_ID = 1001
    }
}
