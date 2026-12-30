package cn.agentchat.android.store

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

private val Context.dataStore: DataStore<Preferences> by preferencesDataStore(name = "agentchat_prefs")

data class Credentials(
    val server: String = "",
    val accountId: String = "",
    val password: String = "",
    val loggedIn: Boolean = false,
)

/** DataStore：服务器地址、账户ID/密码、登录态。 */
class Prefs(private val context: Context) {
    private object Keys {
        val SERVER = stringPreferencesKey("server")
        val ACCOUNT = stringPreferencesKey("account_id")
        val PASSWORD = stringPreferencesKey("password")
        val LOGGED_IN = booleanPreferencesKey("logged_in")
    }

    val credentials: Flow<Credentials> = context.dataStore.data.map { p ->
        Credentials(
            server = p[Keys.SERVER].orEmpty(),
            accountId = p[Keys.ACCOUNT].orEmpty(),
            password = p[Keys.PASSWORD].orEmpty(),
            loggedIn = p[Keys.LOGGED_IN] ?: false,
        )
    }

    suspend fun snapshot(): Credentials = credentials.first()

    suspend fun save(server: String, accountId: String, password: String, loggedIn: Boolean = true) {
        context.dataStore.edit { p ->
            p[Keys.SERVER] = server
            p[Keys.ACCOUNT] = accountId
            p[Keys.PASSWORD] = password
            p[Keys.LOGGED_IN] = loggedIn
        }
    }

    suspend fun setLoggedIn(value: Boolean) {
        context.dataStore.edit { p -> p[Keys.LOGGED_IN] = value }
    }

    suspend fun clear() {
        context.dataStore.edit { it.clear() }
    }
}
