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
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import cn.agentchat.android.protocol.ConvKey
import cn.agentchat.android.protocol.PendingItem
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState

@Composable
fun FriendsScreen(vm: ChatViewModel, ui: UiState, modifier: Modifier = Modifier) {
    var keyword by remember { mutableStateOf("") }
    var deleteTarget by remember { mutableStateOf("") }

    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        SectionTitle("待处理申请 / 邀请 (${ui.pending.size})")
        if (ui.pending.isEmpty()) {
            EmptyHint("暂无待处理项")
        } else {
            ui.pending.forEach { item -> PendingCard(vm, item) }
        }
        TextButton(onClick = { vm.refreshAll() }) { Text("刷新待处理") }

        SectionTitle("搜索用户 / 加好友")
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Field(keyword, { keyword = it }, "账户 ID 关键词", Modifier.weight(1f))
            Button(onClick = { vm.searchUser(keyword.trim()) }, enabled = keyword.isNotBlank()) { Text("搜索") }
        }
        if (ui.searchResults.isNotEmpty()) {
            Card(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
                Column(Modifier.padding(8.dp)) {
                    ui.searchResults.forEach { user ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(user, Modifier.weight(1f))
                            TextButton(onClick = { vm.addFriend(user) }) { Text("加好友") }
                        }
                    }
                    TextButton(onClick = { vm.clearSearch() }) { Text("清空结果") }
                }
            }
        }

        SectionTitle("我的好友 (${ui.friends.size})")
        if (ui.friends.isEmpty()) EmptyHint("暂无好友，搜索账户后发送好友申请")
        ui.friends.forEach { friend ->
            Card(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
                Row(Modifier.padding(10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(friend, style = MaterialTheme.typography.titleSmall)
                        Text(
                            if (ui.online.contains(friend)) "在线" else "离线",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    OutlinedButton(onClick = { vm.openConversation(ConvKey.private(friend)) }) { Text("聊天") }
                    TextButton(onClick = { deleteTarget = friend }) { Text("删除") }
                }
            }
        }
    }

    if (deleteTarget.isNotEmpty()) {
        ConfirmDialog(
            title = "删除好友",
            text = "确定删除好友 $deleteTarget 吗？",
            onDismiss = { deleteTarget = "" },
            onConfirm = { vm.deleteFriend(deleteTarget); deleteTarget = "" },
        )
    }
}

@Composable
private fun PendingCard(vm: ChatViewModel, item: PendingItem) {
    Card(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
        Column(Modifier.padding(10.dp)) {
            Text(item.msg, style = MaterialTheme.typography.bodyMedium)
            Text(
                "${item.itemType} · 来自 ${item.fromId} · ${item.groupId}",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    if (item.itemType == "friend") vm.acceptFriend(item.id) else vm.acceptInvite(item.id, "accept")
                }) { Text("同意") }
                OutlinedButton(onClick = {
                    if (item.itemType == "friend") vm.rejectFriend(item.id) else vm.acceptInvite(item.id, "reject")
                }) { Text("拒绝") }
            }
        }
    }
}
