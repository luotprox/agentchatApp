package cn.agentchat.android.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState

@Composable
fun SettingsScreen(vm: ChatViewModel, ui: UiState, modifier: Modifier = Modifier) {
    var server by remember(ui.server) { mutableStateOf(ui.server) }
    var oldPw by remember { mutableStateOf("") }
    var newPw by remember { mutableStateOf("") }
    var logoutConfirm by remember { mutableStateOf(false) }

    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        SectionTitle("账户")
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(12.dp)) {
                Text("当前账户：${ui.myId}")
                Text("服务器：${ui.server}", style = MaterialTheme.typography.bodySmall)
                Text("连接状态：${ui.conn}", style = MaterialTheme.typography.bodySmall)
                Text("未读总数：${ui.unreadTotal}", style = MaterialTheme.typography.bodySmall)
            }
        }

        SectionTitle("服务器地址")
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Field(server, { server = it }, "host:port", Modifier.weight(1f))
            Button(onClick = { vm.changeServer(server) }, enabled = server.isNotBlank()) { Text("保存并重连") }
        }
        Text("不写端口时自动补 :8765；修改后立即用新地址重连并重新登录。", style = MaterialTheme.typography.labelSmall)

        SectionTitle("修改密码")
        Field(oldPw, { oldPw = it }, "旧密码", password = true)
        Field(newPw, { newPw = it }, "新密码", password = true)
        Button(
            onClick = {
                vm.changePassword(oldPw, newPw)
                vm.syncPassword(newPw)
                oldPw = ""; newPw = ""
            },
            enabled = newPw.isNotEmpty(),
        ) { Text("提交") }

        SectionTitle("在线账户 (${ui.online.size})")
        Card(Modifier.fillMaxWidth()) {
            Text(
                ui.online.joinToString("、").ifEmpty { "暂无在线账户" },
                Modifier.padding(12.dp),
                style = MaterialTheme.typography.bodySmall,
            )
        }

        SectionTitle("Agent 守护进程 (${ui.agents.size})")
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(12.dp)) {
                Text(
                    ui.agents.joinToString("、").ifEmpty { "暂无在线 Agent" },
                    style = MaterialTheme.typography.bodySmall,
                )
                ui.agentStatus.forEach { (k, v) ->
                    Text("$k：$v", style = MaterialTheme.typography.labelSmall)
                }
            }
        }
        TextButton(onClick = { vm.refreshAll() }) { Text("刷新全部状态") }

        SectionTitle("登录")
        Button(onClick = { logoutConfirm = true }) { Text("退出登录") }
        VSpacer(16)
    }

    if (logoutConfirm) {
        ConfirmDialog(
            title = "退出登录",
            text = "将断开连接并清除本地登录态（服务器地址会保留）。",
            onDismiss = { logoutConfirm = false },
            onConfirm = { logoutConfirm = false; vm.logout() },
        )
    }
}
