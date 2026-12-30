package cn.agentchat.android.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import cn.agentchat.android.R
import cn.agentchat.android.net.ConnState
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState

@Composable
fun LoginScreen(vm: ChatViewModel, ui: UiState) {
    val defaultServer = stringResource(R.string.default_server)
    var server by rememberSaveable { mutableStateOf(ui.server.ifBlank { defaultServer }) }
    var id by rememberSaveable { mutableStateOf(ui.myId) }
    var pw by rememberSaveable { mutableStateOf("") }
    var isRegister by rememberSaveable { mutableStateOf(false) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .imePadding()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text("AgentChat", style = MaterialTheme.typography.headlineLarge, color = MaterialTheme.colorScheme.primary)
        Text("手机端 · 连接现有 AgentChat 服务", style = MaterialTheme.typography.bodyMedium)
        Spacer(Modifier.height(24.dp))

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Field(
                    value = server,
                    onValueChange = { server = it },
                    label = "服务器地址",
                    placeholder = "例如 192.168.1.10:8765（不写端口自动补 8765）",
                )
                Field(value = id, onValueChange = { id = it }, label = "账户 ID")
                Field(
                    value = pw,
                    onValueChange = { pw = it },
                    label = "密码",
                    password = true,
                )
                Button(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = {
                        if (isRegister) vm.register(server, id.trim(), pw) else vm.login(server, id.trim(), pw)
                    },
                    enabled = server.isNotBlank() && id.isNotBlank() &&
                            ui.conn != ConnState.CONNECTING && ui.conn != ConnState.RECONNECTING,
                ) {
                    if (ui.conn == ConnState.CONNECTING || ui.conn == ConnState.RECONNECTING) {
                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                        Text("连接中…")
                    } else {
                        Text(if (isRegister) "注册" else "登录")
                    }
                }
                TextButton(
                    modifier = Modifier.align(Alignment.CenterHorizontally),
                    onClick = { isRegister = !isRegister },
                ) { Text(if (isRegister) "已有账户？去登录" else "没有账户？去注册") }
            }
        }

        Spacer(Modifier.height(16.dp))
        val status = when (ui.conn) {
            ConnState.CONNECTED -> "已连接到 ${ui.server}"
            ConnState.CONNECTING -> "正在连接 ${ui.server} …"
            ConnState.RECONNECTING -> "连接中断，正在自动重连…"
            ConnState.DISCONNECTED -> "未连接"
        }
        Text(status, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (ui.connError.isNotEmpty()) {
            Spacer(Modifier.height(6.dp))
            Text(ui.connError, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            Text(
                "若连不上，先用手机浏览器打开 http://$server/ ，能返回 404 即表示网络通。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (ui.lastResult.isNotEmpty()) {
            Spacer(Modifier.height(6.dp))
            Text(
                ui.lastResult,
                style = MaterialTheme.typography.bodyMedium,
                color = if (ui.lastResult.startsWith("正在")) MaterialTheme.colorScheme.onSurfaceVariant
                else MaterialTheme.colorScheme.error,
            )
        }
        if (ui.conn == ConnState.RECONNECTING) {
            TextButton(onClick = { vm.reconnect() }) { Text("立即重连") }
        }
        Spacer(Modifier.height(8.dp))
        Text(
            "手机需与后端处于同一局域网；后端监听 0.0.0.0:8765，无需端口转发。",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
