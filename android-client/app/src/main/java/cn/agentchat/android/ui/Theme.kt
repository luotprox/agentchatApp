package cn.agentchat.android.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.material3.Typography
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val Brand = Color(0xFF3D6FE0)
private val BrandLight = Color(0xFF8FAFFF)

private val DarkColors = darkColorScheme(
    primary = BrandLight,
    secondary = BrandLight,
    background = Color(0xFF121826),
    surface = Color(0xFF1B2436),
    surfaceVariant = Color(0xFF26324A),
    onPrimary = Color(0xFF10203F),
)

private val LightColors = lightColorScheme(
    primary = Brand,
    secondary = Brand,
    background = Color(0xFFF5F7FC),
    surface = Color.White,
    surfaceVariant = Color(0xFFE9EEFA),
)

@Composable
fun AgentChatTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (isSystemInDarkTheme()) DarkColors else LightColors,
        typography = Typography(),
        content = content,
    )
}

/** 按发送者 ID 稳定着色，便于群聊里区分不同成员。 */
fun senderColor(id: String): Color {
    val palette = listOf(
        Color(0xFF3D6FE0), Color(0xFF15A47A), Color(0xFFD2762B),
        Color(0xFFB6488C), Color(0xFF7B62C9), Color(0xFF2A8FBF), Color(0xFFB04A4A),
    )
    val h = id.fold(0) { acc, c -> acc * 31 + c.code }
    return palette[(h and Int.MAX_VALUE) % palette.size]
}
