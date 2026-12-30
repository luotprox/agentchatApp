package cn.agentchat.android

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import cn.agentchat.android.net.ConnState
import cn.agentchat.android.ui.AgentChatTheme
import cn.agentchat.android.ui.ChatScreen
import cn.agentchat.android.ui.ConversationListScreen
import cn.agentchat.android.ui.FriendsScreen
import cn.agentchat.android.ui.GroupsScreen
import cn.agentchat.android.ui.LoginScreen
import cn.agentchat.android.ui.SettingsScreen
import cn.agentchat.android.viewmodel.ChatViewModel
import cn.agentchat.android.viewmodel.UiState

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            AgentChatTheme {
                val vm: ChatViewModel = viewModel()
                AppRoot(vm)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppRoot(vm: ChatViewModel) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    val snackbar = remember { SnackbarHostState() }
    var tab by remember { mutableIntStateOf(0) }

    LaunchedEffect(ui.toast) {
        if (ui.toast.isNotEmpty()) {
            snackbar.showSnackbar(ui.toast)
            vm.consumeToast()
        }
    }

    // SnackbarHost 提到最外层：登录页/聊天页也必须能看到错误与结果提示。
    Scaffold(snackbarHost = { SnackbarHost(snackbar) }) {
        when {
            !ui.loggedIn -> LoginScreen(vm, ui)
            ui.currentKey.isNotEmpty() -> ChatScreen(vm, ui, onBack = vm::closeConversation)
            else -> Scaffold(
                topBar = {
                TopAppBar(
                    colors = TopAppBarDefaults.topAppBarColors(
                        containerColor = MaterialTheme.colorScheme.primary,
                        titleContentColor = MaterialTheme.colorScheme.onPrimary,
                        actionIconContentColor = MaterialTheme.colorScheme.onPrimary,
                    ),
                    title = {
                        Text("AgentChat · ${connLabel(ui)}")
                    },
                    actions = {
                        if (ui.unreadTotal > 0) {
                            BadgedBox(badge = { Badge { Text("${ui.unreadTotal}") } }) {
                                Text("未读", color = MaterialTheme.colorScheme.onPrimary, modifier = Modifier.padding(end = 4.dp))
                            }
                        }
                        IconButton(onClick = { vm.refreshAll() }) {
                            Icon(Icons.Default.Refresh, contentDescription = "刷新")
                        }
                    },
                )
            },
            bottomBar = {
                NavigationBar {
                    val items = listOf("会话", "好友", "群组", "设置")
                    val icons = listOf(Icons.Default.List, Icons.Default.Person, Icons.Default.Home, Icons.Default.Settings)
                    items.forEachIndexed { i, label ->
                        NavigationBarItem(
                            selected = tab == i,
                            onClick = { tab = i },
                            icon = { Icon(icons[i], contentDescription = label) },
                            label = { Text(label) },
                        )
                    }
                }
            },
        ) { padding ->
            when (tab) {
                0 -> ConversationListScreen(vm, ui, Modifier.padding(padding))
                1 -> FriendsScreen(vm, ui, Modifier.padding(padding))
                2 -> GroupsScreen(vm, ui, Modifier.padding(padding))
                3 -> SettingsScreen(vm, ui, Modifier.padding(padding))
            }
        }
        }
    }
}

@Composable
private fun connLabel(ui: UiState): String = when (ui.conn) {
    ConnState.CONNECTED -> ui.myId
    ConnState.CONNECTING -> "连接中…"
    ConnState.RECONNECTING -> "重连中…"
    ConnState.DISCONNECTED -> "未连接"
}

@Composable
internal fun BackIcon(onBack: () -> Unit) {
    IconButton(onClick = onBack) { Icon(Icons.Default.ArrowBack, contentDescription = "返回") }
}
