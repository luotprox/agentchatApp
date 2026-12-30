package cn.agentchat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Badge
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import cn.agentchat.android.protocol.ConvKey
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConversationListScreen(vm: ChatViewModel, ui: UiState, modifier: Modifier = Modifier) {
    var filter by remember { mutableIntStateOf(0) }
    val keys = (ui.friends.map { ConvKey.private(it) } +
            ui.groups.map { ConvKey.group(it) } +
            ui.messages.keys).distinct()
    val visible = keys.filter { key ->
        when (filter) {
            1 -> !ConvKey.isGroup(key)
            2 -> ConvKey.isGroup(key)
            else -> true
        }
    }.sortedByDescending { key -> ui.messages[key]?.lastOrNull()?.time.orEmpty() }

    Column(modifier.fillMaxSize().padding(horizontal = 12.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(vertical = 8.dp)) {
            listOf("全部", "私聊", "群聊").forEachIndexed { i, label ->
                FilterChip(selected = filter == i, onClick = { filter = i }, label = { Text(label) })
            }
        }
        if (visible.isEmpty()) {
            EmptyHint("暂无会话。到「好友」或「群组」页添加好友 / 加入群聊，然后回到这里开始聊天。")
        } else {
            LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                items(visible, key = { it }) { key ->
                    ConversationRow(vm, ui, key)
                }
            }
        }
    }
}

@Composable
private fun ConversationRow(vm: ChatViewModel, ui: UiState, key: String) {
    val name = ConvKey.peer(key)
    val group = ConvKey.isGroup(key)
    val last = ui.messages[key]?.lastOrNull()
    val unread = ui.unread[key] ?: 0
    Card(
        modifier = Modifier.fillMaxWidth().clickable { vm.openConversation(key) },
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
    ) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .clip(CircleShape)
                    .background(if (group) MaterialTheme.colorScheme.primary else senderColor(name)),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    if (group) "群" else name.take(1).uppercase(),
                    color = Color.White,
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        if (group) "$name（群）" else name,
                        style = MaterialTheme.typography.titleSmall,
                        modifier = Modifier.weight(1f, fill = false),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (!group && ui.online.contains(name)) {
                        Text(" 在线", style = MaterialTheme.typography.labelSmall, color = Color(0xFF21B37A))
                    }
                }
                Text(
                    last?.let { "${if (it.from == ui.myId) "我" else it.from}：${if (it.isFile) "[${it.fileType}] " else ""}${it.content}" }
                        ?: "点击查看聊天记录",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Column(horizontalAlignment = Alignment.End) {
                Text(last?.time?.takeLast(8).orEmpty(), style = MaterialTheme.typography.labelSmall)
                if (unread > 0) Badge { Text("$unread") }
            }
        }
    }
}
