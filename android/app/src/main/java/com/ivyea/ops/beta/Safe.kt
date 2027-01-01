package com.ivyea.ops.beta

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.security.KeyStore
import java.security.MessageDigest
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal fun keyHash(input: String): String = java.util.Base64.getUrlEncoder().withoutPadding()
    .encodeToString(MessageDigest.getInstance("SHA-256").digest(input.toByteArray()))

internal class Safe(context: Context) {
    private val prefs = context.getSharedPreferences("beta-v1", Context.MODE_PRIVATE)
    private val alias = "ivyea.mobile.beta.v1"
    companion object { private val lock = Any() }
    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256).build())
        return generator.generateKey()
    }
    private fun put(id: String, value: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        cipher.updateAAD(id.toByteArray())
        check(cipher.iv.size == 12)
        val bytes = cipher.iv + cipher.doFinal(value.toByteArray())
        if (!prefs.edit().putString(id, Base64.encodeToString(bytes, Base64.NO_WRAP)).commit())
            throw ApiError("无法保存本机记录，请检查剩余空间")
    }
    private fun get(id: String): String? {
        val raw = prefs.getString(id, null) ?: return null
        val bytes = Base64.decode(raw, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes, 0, 12))
        cipher.updateAAD(id.toByteArray())
        return String(cipher.doFinal(bytes, 12, bytes.size - 12))
    }
    fun load(): List<Peer> = synchronized(lock) {
        get("devices")?.let { JSONObject(it).list("peers") { item -> Peer.from(item) } } ?: emptyList()
    }
    fun save(peers: List<Peer>) = synchronized(lock) {
        val removed = load().map { it.key }.toSet() - peers.map { it.key }.toSet()
        put("devices", json("peers" to JSONArray(peers.map { it.data() })).toString())
        if (removed.isNotEmpty()) {
            val edit = prefs.edit()
            removed.forEach { peer ->
                val prefix = keyHash(peer)
                prefs.all.keys.filter { it.startsWith(prefix) }.forEach { edit.remove(it) }
            }
            edit.apply()
        }
    }
    fun draft(peer: String, thread: String?, text: String? = null): String = synchronized(lock) {
        val key = keyHash(peer) + ".draft." + keyHash(thread.orEmpty())
        if (text == null) return@synchronized get(key).orEmpty()
        if (load().none { it.key == peer }) return@synchronized ""
        if (text.isEmpty()) prefs.edit().remove(key).apply() else put(key, text)
        text
    }
    /** Cache only the overview. Detailed task approvals must be freshly requested. */
    fun seen(peer: Peer, data: JSONObject, overview: Overview, time: Long): Boolean = synchronized(lock) {
        if (load().none { it.key == peer.key }) return@synchronized false
        val prefix = keyHash(peer.key)
        val revocation = prefs.getLong("$prefix.invalid", 0L)
        if (time <= revocation) return@synchronized false
        if (revocation > 0) prefs.edit().remove("$prefix.invalid").apply()
        val previous = get("$prefix.alerts")?.let { JSONObject(it) }
        if (previous != null && previous.optLong("last") >= time) return@synchronized false
        val before = previous?.strings("ids")?.toSet()
        val alerts = overview.alerts()
        val unique = (alerts + before.orEmpty()).take(1000)
        put("$prefix.alerts", json("ids" to JSONArray(unique), "last" to time).toString())
        val cached = json("at" to System.currentTimeMillis(), "summary" to data).toString()
        if (cached.length < 180_000) put("$prefix.cache", cached) else prefs.edit().remove("$prefix.cache").apply()
        before != null && (alerts - before).isNotEmpty()
    }
    fun invalidate(peer: Peer) = synchronized(lock) {
        val prefix = keyHash(peer.key)
        if (load().any { it.key == peer.key })
            prefs.edit().remove("$prefix.cache").remove("$prefix.alerts")
                .putLong("$prefix.invalid", System.currentTimeMillis()).apply()
    }
    fun invalid(peer: Peer) = prefs.contains(keyHash(peer.key) + ".invalid")
    fun cached(peer: Peer): Board = synchronized(lock) {
        if (invalid(peer)) return@synchronized Board(peer, failure = if (peer.server) "请重新登录服务器" else "授权失效，请在电脑检查", revoked = true)
        val cached = get(keyHash(peer.key) + ".cache")?.let { JSONObject(it) }
        if (cached != null && System.currentTimeMillis() - cached.getLong("at") in 0..86_400_000L)
            Board(peer, Overview(cached.getJSONObject("summary")), "等待重新连接", cached.getLong("at"))
        else Board(peer)
    }
    fun notices(): Boolean = prefs.getBoolean("notify", false)
    fun notices(value: Boolean) { prefs.edit().putBoolean("notify", value).apply() }
}
