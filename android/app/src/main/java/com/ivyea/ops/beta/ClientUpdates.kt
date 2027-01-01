package com.ivyea.ops.beta

import android.content.Context
import android.content.SharedPreferences
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.CookieJar
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import java.io.IOException
import java.time.Instant
import java.util.concurrent.TimeUnit

private const val OWNER_REPO = "Hector-xue/IvyeaOps"
private const val FEED = "https://api.github.com/repos/$OWNER_REPO/releases?per_page=50"
private const val ASSET = "IvyeaOps-Client-Android.apk"
private const val HOUR = 3600000L
private const val INTERVAL = 12 * HOUR
private const val SNOOZE = 24 * HOUR
private val versionPattern = Regex("""(0|[1-9][0-9]{0,14})\.(0|[1-9][0-9]{0,14})\.(0|[1-9][0-9]{0,14})""")
private val digestPattern = Regex("sha256:[0-9a-f]{64}")

internal data class ClientVersion private constructor(val major: Long, val minor: Long, val patch: Long) :
    Comparable<ClientVersion> {
    override fun compareTo(other: ClientVersion) =
        compareValuesBy(this, other, ClientVersion::major, ClientVersion::minor, ClientVersion::patch)
    override fun toString() = "$major.$minor.$patch"

    companion object {
        fun parse(input: String): ClientVersion? {
            if (input.length > 47) return null
            val (a, b, c) = versionPattern.matchEntire(input)?.destructured ?: return null
            return ClientVersion(a.toLongOrNull() ?: return null, b.toLongOrNull() ?: return null,
                c.toLongOrNull() ?: return null)
        }
    }
}

internal data class AndroidRelease(val version: ClientVersion, val digest: String) {
    init { require(digestPattern.matches(digest)) }
    // Neither the cache nor release JSON can provide a URL to launch.
    val url get() = "https://github.com/$OWNER_REPO/releases/download/client-v$version/$ASSET"
    fun newerThan(installed: String) = ClientVersion.parse(installed)?.let { version > it } == true
}

internal fun latestAndroidRelease(feed: JSONArray, onRejected: (ClientVersion) -> Unit = {}): AndroidRelease? {
    var best: AndroidRelease? = null
    for (i in 0 until feed.length()) {
        val release = feed.optJSONObject(i) ?: continue
        if (release.opt("draft") != false || release.opt("prerelease") != false) continue
        val tag = release.opt("tag_name") as? String ?: continue
        if (!tag.startsWith("client-v")) continue
        val version = ClientVersion.parse(tag.removePrefix("client-v")) ?: continue
        if (best != null && best.version >= version) continue
        val assets = release.optJSONArray("assets") ?: continue
        val matches = (0 until assets.length()).asSequence().mapNotNull { assets.optJSONObject(it) }
            .filter { it.opt("name") == ASSET }.take(2).toList()
        if (matches.isEmpty()) continue
        val apk = matches.singleOrNull()
        val digest = apk?.opt("digest") as? String
        if (apk == null || apk.opt("state") != "uploaded" || digest == null || !digestPattern.matches(digest)) {
            onRejected(version)
            continue
        }
        val candidate = AndroidRelease(version, digest)
        if (apk.opt("browser_download_url") == candidate.url) best = candidate else onRejected(version)
    }
    return best
}

internal fun updateDue(now: Long, last: Long, blocked: Long, manual: Boolean): Boolean {
    if (blocked > now && blocked - now <= 7 * 24 * HOUR) return false
    return manual || last <= 0 || now < last || now - last >= INTERVAL
}

internal fun updateReminder(now: Long, version: String, postponed: String?, at: Long) =
    version != postponed || now < at || now - at >= SNOOZE

internal fun retryAfterLimit(now: Long, retrySeconds: String?, resetEpoch: String?): Long {
    val delay = retrySeconds?.toLongOrNull()?.coerceIn(0, 604800)?.times(1000) ?: 0L
    val reset = resetEpoch?.toLongOrNull()?.takeIf { it in (now / 1000)..(now / 1000 + 604800) }
    return maxOf(now + 60000L, now + delay, (reset ?: 0L) * 1000L)
}

private class RateLimited(val until: Long) : IOException()

private object PublicReleases {
    // Separate from Web sessions, desktop pairings, authentication and custom trust.
    private val http = OkHttpClient.Builder().cookieJar(CookieJar.NO_COOKIES)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
        .connectTimeout(5, TimeUnit.SECONDS).callTimeout(12, TimeUnit.SECONDS).build()

    fun read(): JSONArray {
        val request = Request.Builder().url(FEED)
            .header("Accept", "application/vnd.github+json")
            .header("User-Agent", "IvyeaOps-Android-Update").build()
        return http.newCall(request).execute().use { response ->
            if (response.code == 403 || response.code == 429) {
                throw RateLimited(retryAfterLimit(System.currentTimeMillis(),
                    response.header("Retry-After"), response.header("X-RateLimit-Reset")))
            }
            if (response.code != 200) throw IOException()
            val body = response.body ?: throw IOException()
            val type = body.contentType()
            if (type == null || type.type != "application" || (type.subtype != "json" && !type.subtype.endsWith("+json")))
                throw IOException()
            val source = body.source()
            if (source.request(8L * 1024 * 1024 + 1)) throw IOException()
            JSONArray(source.readUtf8())
        }
    }
}

internal class AndroidUpdates(private val context: Context, private val scope: CoroutineScope) {
    private lateinit var prefs: SharedPreferences
    private var last = 0L
    private var blocked = 0L
    private var postponed: String? = null
    private var postponedAt = 0L
    private var testFeed: (() -> JSONArray)? = null
    var ready by mutableStateOf(false)
        private set
    var automatic by mutableStateOf(true)
        private set
    var checking by mutableStateOf(false)
        private set
    var offer by mutableStateOf<AndroidRelease?>(null)
        private set
    var banner by mutableStateOf(false)
        private set
    var details by mutableStateOf(false)
        private set
    var status by mutableStateOf("")
        private set

    init {
        scope.launch {
            prefs = withContext(Dispatchers.IO) {
                context.getSharedPreferences("client-updates", Context.MODE_PRIVATE).apply { contains("automatic") }
            }
            automatic = prefs.getBoolean("automatic", true)
            last = prefs.getLong("last", 0)
            blocked = prefs.getLong("blocked", 0)
            postponed = prefs.getString("postponed", null)
            postponedAt = prefs.getLong("postponedAt", 0)
            val version = ClientVersion.parse(prefs.getString("version", null).orEmpty())
            val digest = prefs.getString("digest", null).orEmpty()
            if (version != null && digestPattern.matches(digest)) {
                offer = AndroidRelease(version, digest).takeIf { it.newerThan(BuildConfig.VERSION_NAME) }
            }
            ready = true
            check()
        }
    }

    // Instrumentation supplies only data, never a hostname or certificate.
    fun useTestFeed(provider: () -> JSONArray) {
        kotlin.check(BuildConfig.DEBUG)
        testFeed = provider
    }

    fun setAutomaticChecks(value: Boolean) {
        if (!ready) return
        automatic = value
        prefs.edit().putBoolean("automatic", value).apply()
        if (value) check() else banner = false
    }

    fun show() { if (offer != null && !checking) details = true }
    fun later() {
        postponed = offer?.version?.toString()
        postponedAt = System.currentTimeMillis()
        details = false
        banner = false
        prefs.edit().putString("postponed", postponed).putLong("postponedAt", postponedAt).apply()
    }

    private fun refreshBanner(now: Long) {
        banner = automatic && offer?.let {
            updateReminder(now, it.version.toString(), postponed, postponedAt)
        } == true
    }

    fun check(manual: Boolean = false) {
        if (!ready || checking || details || !automatic && !manual) return
        val now = System.currentTimeMillis()
        refreshBanner(now)
        val injected = testFeed
        if (BuildConfig.DEBUG && injected == null && !manual) return
        if (!updateDue(now, last, blocked, manual)) {
            if (manual) status = limitMessage()
            return
        }
        checking = true
        status = ""
        scope.launch {
            try {
                val installed = ClientVersion.parse(BuildConfig.VERSION_NAME)
                var unverified = false
                val latest = withContext(Dispatchers.IO) {
                    val records = if (BuildConfig.DEBUG && injected != null) injected() else PublicReleases.read()
                    latestAndroidRelease(records) { if (installed != null && it > installed) unverified = true }
                }
                offer = latest?.takeIf { it.newerThan(BuildConfig.VERSION_NAME) }
                details = manual && offer != null
                status = when {
                    installed == null -> "无法核对当前应用版本"
                    offer == null && unverified -> "新版安装包的来源或摘要暂时无法核实，请稍后重试"
                    latest == null -> "GitHub 暂无可核对的 Android 安装包"
                    offer == null -> "未发现更新版本"
                    else -> ""
                }
                last = System.currentTimeMillis()
                blocked = 0L
                prefs.edit().putLong("last", last).remove("blocked")
                    .putString("version", offer?.version?.toString()).putString("digest", offer?.digest).apply()
            } catch (e: CancellationException) {
                throw e
            } catch (e: RateLimited) {
                blocked = e.until
                prefs.edit().putLong("blocked", blocked).apply()
                status = limitMessage()
            } catch (_: Exception) {
                status = "暂时无法从 GitHub 检查更新，请检查网络后重试"
                // A failed automatic check observes the same interval, manual checks stay available.
                last = System.currentTimeMillis()
                prefs.edit().putLong("last", last).apply()
            } finally {
                checking = false
                refreshBanner(System.currentTimeMillis())
            }
        }
    }

    private fun limitMessage() = "GitHub 暂时限制访问，请在 " +
        Instant.ofEpochMilli(blocked).toString().stamp() + " 后重试"
}
