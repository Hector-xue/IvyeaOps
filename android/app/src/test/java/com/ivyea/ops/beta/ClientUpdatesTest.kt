package com.ivyea.ops.beta

import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test

class ClientUpdatesTest {
    private val hash = "sha256:" + "a4".repeat(32)
    private val name = "IvyeaOps-Client-Android.apk"
    private fun url(version: String) =
        "https://github.com/Hector-xue/IvyeaOps/releases/download/client-v$version/$name"
    private fun apk(v: String) = json("name" to name, "state" to "uploaded",
        "browser_download_url" to url(v), "digest" to hash)
    private fun release(v: String) = json("tag_name" to "client-v$v", "draft" to false,
        "prerelease" to false, "assets" to JSONArray().put(apk(v)))
    private fun feed(vararg versions: String) = JSONArray(versions.map { release(it) })

    @Test fun stableSemanticOrderAndNoRollback() {
        val best = requireNotNull(latestAndroidRelease(feed("0.2.9", "0.10.0", "0.9.11", "0.2.10")))
        assertEquals("0.10.0", best.version.toString())
        assertTrue(best.newerThan("0.9.100"))
        assertFalse(best.newerThan("0.10.0"))
        assertFalse(best.newerThan("1.0.0"))
        assertFalse(best.newerThan("unknown"))
        assertEquals(hash, best.digest)
        assertEquals(url("0.10.0"), best.url)
        assertEquals("1.0.0", latestAndroidRelease(feed("0.99.9", "1.0.0"))?.version.toString())
    }

    @Test fun malformedOrUnrelatedVersionsAreNotCandidates() {
        for (v in listOf("1.2", "1.2.3.4", "01.2.3", "1.2.03", "1.2.3-beta.4",
            "1.2.3+release", "1.2.-1", "1.2.3 ", "1.2.3/../app", "9223372036854775808.1.0")) {
            assertNull(v, ClientVersion.parse(v))
            assertNull(latestAndroidRelease(feed(v)))
        }
        val records = JSONArray().put(release("2.0.0").put("tag_name", "v2.0.0"))
            .put(release("4.0.0").put("draft", true)).put(release("3.0.0").put("prerelease", true))
            .put(release("6.0.0").put("draft", "false")).put(json("tag_name" to "client-v8.0.0"))
        assertNull(latestAndroidRelease(records))
    }

    @Test fun uploadedUniqueApkAndSha256Required() {
        val unsafe = listOf(
            JSONArray(), JSONArray().put(apk("1.2.3").put("name", "x.apk")),
            JSONArray().put(apk("1.2.3")).put(apk("1.2.3")),
            JSONArray().put(apk("1.2.3").put("state", "new")),
            JSONArray().put(apk("1.2.3").put("digest", "sha256:" + "x".repeat(64))),
            JSONArray().put(apk("1.2.3").put("digest", hash.dropLast(1))),
            JSONArray().put(apk("1.2.3").put("digest", hash.uppercase())),
            JSONArray().put(apk("1.2.3").apply { remove("digest") }))
        for (assets in unsafe) {
            assertNull(latestAndroidRelease(JSONArray().put(release("1.2.3").put("assets", assets))))
        }
        val ok = JSONArray().put(release("2.0.0").put("assets", JSONArray()))
            .put(release("1.2.3").put("assets", JSONArray().put(json("name" to "Windows.exe")).put(apk("1.2.3"))))
        assertEquals(url("1.2.3"), latestAndroidRelease(ok)?.url)
    }

    @Test fun neverUseForeignOriginsOrEvenVariantPaths() {
        val good = url("1.2.3")
        for (bad in listOf(good.replace("https:", "http:"), good.replace("github.com", "github.com.invalid"),
            good.replace("github.com", "github.com@invalid.example"), good + "?dl=1", good + "#part",
            good.replace("Hector-xue", "other"), url("1.2.4"), good.replace(".apk", ".zip"))) {
            val record = release("1.2.3")
            record.getJSONArray("assets").getJSONObject(0).put("browser_download_url", bad)
            var rejected: ClientVersion? = null
            assertNull(latestAndroidRelease(JSONArray().put(record)) { rejected = it })
            assertEquals("1.2.3", rejected.toString())
        }
    }

    @Test fun foregroundThrottleSnoozeAndRateLimit() {
        val hour = 3600000L
        val now = 1800000000000L
        assertTrue(updateDue(now, 0, 0, false))
        assertFalse(updateDue(now, now - 12 * hour + 1, 0, false))
        assertTrue(updateDue(now, now - 12 * hour, 0, false))
        assertTrue(updateDue(now, now - hour, 0, true))
        assertTrue(updateDue(now, now + hour, 0, false))
        val limit = retryAfterLimit(now, "60", (now / 1000 + 320).toString())
        assertEquals(now + 320000, limit)
        assertFalse(updateDue(now, 0, limit, true))
        assertTrue(updateDue(limit, 0, limit, true))
        assertFalse(updateReminder(now, "0.2.0", "0.2.0", now - 24 * hour + 1))
        assertTrue(updateReminder(now, "0.2.0", "0.2.0", now - 24 * hour))
        assertTrue(updateReminder(now, "0.2.1", "0.2.0", now - hour))
    }
}
