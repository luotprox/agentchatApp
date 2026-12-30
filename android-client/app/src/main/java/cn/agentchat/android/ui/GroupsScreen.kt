package cn.agentchat.android.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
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
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState

@Composable
fun GroupsScreen(vm: ChatViewModel, ui: UiState, modifier: Modifier = Modifier) {
    var showCreate by remember { mutableStateOf(false) }
    var gid by remember { mutableStateOf("") }
    var gname by remember { mutableStateOf("") }
    var joinId by remember { mutableStateOf("") }
    var membersFor by remember { mutableStateOf("") }
    var inviteFor by remember { mutableStateOf("") }
    var inviteTarget by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf<Pair<String, String>?>(null) }

    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        SectionTitle("群组操作")
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { showCreate = true }) { Text("创建群聊") }
            Button(onClick = { vm.refreshAll() }) { Text("刷新") }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Field(joinId, { joinId = it }, "群组 ID / 名称", Modifier.weight(1f))
            OutlinedButton(onClick = { vm.joinGroup(joinId.trim()) }, enabled = joinId.isNotBlank()) { Text("加入") }
            TextButton(onClick = { vm.checkGroup(joinId.trim()) }, enabled = joinId.isNotBlank()) { Text("查询") }
        }

        SectionTitle("我的群聊 (${ui.groups.size})")
        if (ui.groups.isEmpty()) EmptyHint("暂未加入任何群组")
        ui.groups.forEach { group ->
            Card(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                Column(Modifier.padding(10.dp)) {
                    Text(group, style = MaterialTheme.typography.titleSmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        OutlinedButton(onClick = { vm.openConversation(ConvKey.group(group)) }) { Text("聊天") }
                        TextButton(onClick = {
                            membersFor = group
                            vm.requestGroupMembers(group)
                        }) { Text("成员") }
                        TextButton(onClick = { inviteFor = group }) { Text("邀请") }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        TextButton(onClick = { confirm = "退出群聊" to group }) { Text("退群") }
                        TextButton(onClick = { confirm = "解散群聊" to group }) { Text("解散") }
                    }
                }
            }
        }
    }

    if (showCreate) {
        SimpleDialog(
            title = "创建群聊",
            onDismiss = { showCreate = false },
            onConfirm = {
                vm.createGroup(gid.trim(), gname.trim())
                gid = ""; gname = ""; showCreate = false
            },
        ) {
            Field(gid, { gid = it }, "群组 ID（必填）")
            VSpacer(8)
            Field(gname, { gname = it }, "群名称（必填）")
            Text("后端要求 group_id 与 group_name 同时提供。", style = MaterialTheme.typography.labelSmall)
        }
    }

    if (inviteFor.isNotEmpty()) {
        SimpleDialog(
            title = "邀请好友加入 $inviteFor",
            onDismiss = { inviteFor = "" },
            onConfirm = {
                vm.groupInvite(inviteTarget.trim(), inviteFor)
                inviteTarget = ""; inviteFor = ""
            },
            confirmLabel = "发送邀请",
        ) {
            Field(inviteTarget, { inviteTarget = it }, "好友账户 ID")
            Text("只能邀请已互为好友的账户。", style = MaterialTheme.typography.labelSmall)
        }
    }

    if (membersFor.isNotEmpty()) {
        AlertDialog(
            onDismissRequest = { membersFor = "" },
            title = { Text("群成员：${ui.groupName.ifEmpty { membersFor }}") },
            text = {
                Column {
                    Text("群主：${ui.groupOwner}，共 ${ui.groupMembers.size} 人", style = MaterialTheme.typography.labelSmall)
                    if (ui.groupMembers.isEmpty()) EmptyHint("点「成员」按钮后从服务端加载")
                    ui.groupMembers.forEach { member ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(member, Modifier.weight(1f))
                            if (member != ui.myId && ui.groupOwner == ui.myId) {
                                TextButton(onClick = { vm.kickMember(membersFor, member) }) { Text("踢出") }
                            }
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { membersFor = "" }) { Text("关闭") } },
        )
    }

    confirm?.let { (action, group) ->
        ConfirmDialog(
            title = action,
            text = "确定对群 $group 执行「$action」吗？",
            onDismiss = { confirm = null },
            onConfirm = {
                if (action == "退出群聊") vm.leaveGroup(group) else vm.removeGroup(group)
                confirm = null
            },
        )
    }
}
