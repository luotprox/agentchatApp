package cn.agentchat.android

import android.app.Application
import cn.agentchat.android.net.HttpApi
import cn.agentchat.android.store.Prefs

class AgentChatApp : Application() {
    lateinit var prefs: Prefs
        private set
    lateinit var httpApi: HttpApi
        private set

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        httpApi = HttpApi(this)
    }
}
