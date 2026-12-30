package cn.agentchat.android.ui

import android.app.Activity
import android.content.Context
import android.media.projection.MediaProjectionManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Send
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import cn.agentchat.android.BackIcon
import cn.agentchat.android.net.ChatSocket
import cn.agentchat.android.protocol.ChatMsg
import cn.agentchat.android.protocol.ConvKey
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState
import coil.compose.AsyncImage

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(vm: ChatViewModel, ui: UiState, onBack: () -> Unit) {
    val key = ui.currentKey
    val group = ConvKey.isGroup(key)
    val peer = ConvKey.peer(key)
    val messages = ui.messages[key].orEmpty()
    val listState = rememberLazyListState()
    var input by remember(key) { mutableStateOf("") }
    var mentionDialog by remember { mutableStateOf(false) }
    var previewUrl by remember { mutableStateOf("") }
    var shareDialog by remember { mutableStateOf(false) }
    var shareAgent by remember { mutableStateOf("") }
    var shareInterval by remember { mutableStateOf(20) }
    val context = LocalContext.current

    val pickFile = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) vm.sendFile(key, uri)
    }
    // 客户端本机抓屏：系统 MediaProjection 授权
    val projectionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK) {
            vm.onLocalCaptureGranted(result.resultCode, result.data, shareAgent, shareInterval)
        } else {
            vm.toast("未获得系统录屏授权，已取消本机抓屏")
        }
    }

    LaunchedEffect(messages.size) {
        if (messages.isNotEmpty()) listState.animateScrollToItem(messages.size - 1)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.primary,
                    titleContentColor = MaterialTheme.colorScheme.onPrimary,
                    actionIconContentColor = MaterialTheme.colorScheme.onPrimary,
                    navigationIconContentColor = MaterialTheme.colorScheme.onPrimary,
                ),
                navigationIcon = { BackIcon(onBack) },
                title = {
                    Column {
                        Text(if (group) (ui.groupName.ifEmpty { "$peer（群）" }) else peer)
                        val status = ui.agentStatus[peer]
                        if (!status.isNullOrEmpty()) {
                            Text("Agent 状态：$status", style = MaterialTheme.typography.labelSmall)
                        }
                    }
                },
                actions = {
                    if (group) {
                        TextButton(onClick = { mentionDialog = true }) { Text("@", color = MaterialTheme.colorScheme.onPrimary) }
                        TextButton(onClick = { vm.requestGroupMembers(peer) }) {
                            Text("成员 ${ui.groupMembers.size}", color = MaterialTheme.colorScheme.onPrimary)
                        }
                    }
                    TextButton(
                        onClick = {
                            if (ui.screenSharing) {
                                vm.stopScreenShare()
                            } else {
                                shareDialog = true
                            }
                        },
                    ) { Text(if (ui.screenSharing) "停止共享" else "屏幕共享", color = MaterialTheme.colorScheme.onPrimary) }
                    IconButton(onClick = { vm.openConversation(key) }) {
                        Icon(Icons.Default.Refresh, contentDescription = "拉取历史")
                    }
                },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).imePadding()) {
            if (ui.uploading) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (ui.screenSharing) {
                val srcLabel = if (ui.screenSource == "client") "正在抓拍本机手机屏幕并上传" else "正在查看服务端机器屏幕"
                Text(
                    "$srcLabel：仅回显本人与指定 Agent，不发给聊天对方；" +
                        "帧存独立表（30 天自动清理）、不计聊天记录与未读，已收 ${ui.screenFrameCount} 帧" +
                        if (ui.screenAgentId.isNotEmpty()) "；Agent ${ui.screenAgentId} 每 ${ui.screenInterval}s 周期查看分析" else "",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
                )
            }
            LazyColumn(
                state = listState,
                modifier = Modifier.weight(1f).padding(horizontal = 12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 10.dp),
            ) {
                items(messages, key = { it.localId }) { m ->
                    MessageBubble(
                        m = m,
                        mine = m.from == ui.myId,
                        server = ui.server,
                        onImage = { previewUrl = it },
                        onDownload = { vm.downloadAndOpen(m) },
                    )
                }
            }
            Row(
                Modifier.fillMaxWidth().padding(8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                IconButton(onClick = { pickFile.launch("*/*") }) {
                    Icon(Icons.Default.Add, contentDescription = "发送文件")
                }
                OutlinedTextField(
                    value = input,
                    onValueChange = { input = it },
                    modifier = Modifier.weight(1f).heightIn(max = 120.dp),
                    placeholder = { Text(if (group) "输入消息，@ 可提及成员" else "输入消息") },
                    maxLines = 4,
                )
                IconButton(
                    onClick = {
                        vm.sendText(key, input)
                        input = ""
                    },
                    enabled = input.isNotBlank(),
                ) { Icon(Icons.Default.Send, contentDescription = "发送") }
            }
        }
    }

    if (mentionDialog) {
        AlertDialog(
            onDismissRequest = { mentionDialog = false },
            title = { Text("选择要 @ 的成员") },
            text = {
                Column {
                    if (ui.groupMembers.isEmpty()) Text("暂无成员信息，点顶部「成员」刷新")
                    ui.groupMembers.filter { it != ui.myId }.forEach { member ->
                        Text(
                            member,
                            modifier = Modifier.fillMaxWidth().padding(8.dp).clickable {
                                input = (input.trimEnd() + " @$member ").trimStart()
                                mentionDialog = false
                            },
                        )
                    }
                }
            },
            confirmButton = { TextButton(onClick = { mentionDialog = false }) { Text("关闭") } },
        )
    }

    if (previewUrl.isNotEmpty()) {
        AlertDialog(
            onDismissRequest = { previewUrl = "" },
            title = { Text("图片预览") },
            text = {
                AsyncImage(
                    model = previewUrl,
                    contentDescription = "图片预览",
                    modifier = Modifier.fillMaxWidth().heightIn(max = 420.dp),
                    contentScale = ContentScale.Fit,
                )
            },
            confirmButton = { TextButton(onClick = { previewUrl = "" }) { Text("关闭") } },
        )
    }

    if (shareDialog) {
        var source by remember { mutableStateOf("server") }
        var agent by remember {
            mutableStateOf(shareAgent.ifEmpty { ui.agents.firstOrNull { it != ui.myId }.orEmpty() })
        }
        var interval by remember { mutableStateOf(shareInterval.toString()) }
        var serverPassword by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { shareDialog = false },
            title = { Text("实时截图 · 选择画面来源") },
            text = {
                Column {
                    Text("画面来源：", style = MaterialTheme.typography.labelMedium)
                    Row(modifier = Modifier.padding(top = 4.dp)) {
                        FilterChip(
                            selected = source == "server",
                            onClick = { source = "server" },
                            label = { Text("服务端机器画面") },
                        )
                        Spacer(Modifier.width(8.dp))
                        FilterChip(
                            selected = source == "client",
                            onClick = { source = "client" },
                            label = { Text("本机手机画面") },
                        )
                    }
                    if (source == "server") {
                        Text(
                            "高危操作：开启后由服务端采集服务端所在机器的实时画面，仅回显本人与下方指定 Agent，" +
                                "不发给聊天对方、不采集手机屏幕。请输入服务端机器的系统锁屏密码" +
                                "（由服务端 PAM 实时校验，随服务端系统密码同步变化，不落盘）。截图存独立表，30 天后自动清理。",
                            style = MaterialTheme.typography.bodySmall,
                        )
                        OutlinedTextField(
                            value = serverPassword,
                            onValueChange = { serverPassword = it },
                            label = { Text("服务端机器系统锁屏密码") },
                            visualTransformation = PasswordVisualTransformation(),
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                        )
                    } else {
                        Text(
                            "由本机系统录屏授权后抓拍手机当前画面并上传独立截图表，由自己发起、无需服务端锁屏密码；" +
                                "仅回显本人与下方指定 Agent，不发给聊天对方，30 天后自动清理。",
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.padding(top = 8.dp),
                        )
                    }
                    Text(
                        "周期查看并分析截图的 Agent（${agent.ifEmpty { "不指派" }}）：",
                        style = MaterialTheme.typography.labelMedium,
                        modifier = Modifier.padding(top = 8.dp),
                    )
                    val agentChoices = listOf("") + ui.agents.filter { it != ui.myId }
                    Column {
                        agentChoices.forEach { a ->
                            FilterChip(
                                selected = agent == a,
                                onClick = { agent = a },
                                label = { Text(a.ifEmpty { "不指派" }) },
                            )
                        }
                    }
                    OutlinedTextField(
                        value = interval,
                        onValueChange = { interval = it },
                        label = { Text("Agent 查看间隔（秒，2–300）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                    )
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    val sec = interval.toIntOrNull()?.coerceIn(2, 300) ?: 20
                    shareAgent = agent
                    shareInterval = sec
                    if (source == "server") {
                        if (serverPassword.isEmpty()) {
                            vm.toast("请输入服务端机器的系统锁屏密码")
                            return@TextButton
                        }
                        shareDialog = false
                        vm.startScreenShare(agent, sec, serverPassword)
                    } else {
                        shareDialog = false
                        val mgr = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE)
                                as MediaProjectionManager
                        projectionLauncher.launch(mgr.createScreenCaptureIntent())
                    }
                }) { Text(if (source == "server") "验证并开启" else "授权并开启") }
            },
            dismissButton = { TextButton(onClick = { shareDialog = false }) { Text("取消") } },
        )
    }
}

@Composable
private fun MessageBubble(
    m: ChatMsg,
    mine: Boolean,
    server: String,
    onImage: (String) -> Unit,
    onDownload: () -> Unit,
) {
    val bg = if (mine) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = if (mine) Alignment.End else Alignment.Start,
    ) {
        Text(
            if (mine) "我" else m.from,
            style = MaterialTheme.typography.labelSmall,
            fontWeight = FontWeight.Bold,
            color = if (mine) MaterialTheme.colorScheme.primary else senderColor(m.from),
            modifier = Modifier.padding(horizontal = 6.dp),
        )
        Card(
            colors = CardDefaults.cardColors(containerColor = bg),
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier.widthIn(max = 300.dp),
        ) {
            Column(Modifier.padding(10.dp)) {
                if (m.isFile) {
                    val url = ChatSocket.httpBase(server).let { base ->
                        val path = m.fileUrl.ifEmpty { if (m.fileId.isNotEmpty()) "/file/${m.fileId}" else "" }
                        if (path.isEmpty()) "" else base + path
                    }
                    if (m.fileType == "image" && url.isNotEmpty()) {
                        AsyncImage(
                            model = url,
                            contentDescription = m.displayName,
                            modifier = Modifier
                                .size(200.dp)
                                .clip(RoundedCornerShape(8.dp))
                                .clickable { onImage(url) },
                            contentScale = ContentScale.Crop,
                        )
                    }
                    Text(
                        "[${when (m.fileType) { "image" -> "图片"; "video" -> "视频"; else -> "文件" }}] ${m.displayName}",
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier.padding(top = 6.dp).clickable { onDownload() },
                    )
                    Text(
                        "${humanSize(m.fileSize)} · 点击下载/打开",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.clickable { onDownload() },
                    )
                } else {
                    Text(m.content, style = MaterialTheme.typography.bodyMedium)
                }
                Text(
                    m.time.takeLast(8),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.align(Alignment.End),
                )
            }
        }
    }
}

internal fun humanSize(size: Long): String = when {
    size >= 1024 * 1024 -> "%.1f MB".format(size / 1024.0 / 1024.0)
    size >= 1024 -> "%.1f KB".format(size / 1024.0)
    else -> "$size B"
}
