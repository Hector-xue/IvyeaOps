package com.ivyea.ops.beta

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.yield
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException
import java.net.SocketTimeoutException
import javax.net.ssl.SSLHandshakeException

class PeerPolicyTest {
    private val primary = "https://192.168.2.10:48631"
    private val tail = "https://100.65.9.1:48631"
    private val recovered = "https://192.168.2.20:48631"
    private fun peer(id: String) = Peer(id, "测试工作台", primary,
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "site", "synthetic-access-token", true,
        listOf(primary, tail, tail))

    // A previously had to wait until B's connection timeout before a second refresh.
    @Test fun oneSlowPeerDoesNotBlockNextRefreshAndSamePeerDoesNotOverlap() = runBlocking {
        val polls = PeerPolls()
        val started = CompletableDeferred<Unit>()
        var fast = 0
        polls.start(this, "B") {
            started.complete(Unit)
            awaitCancellation()
        }
        withTimeout(3_000) {
            started.await()
            repeat(2) {
                polls.start(this, "A") { fast++ }
                polls.start(this, "B") { fail("B must not overlap") }
                while (polls.busy("A")) yield()
            }
        }
        assertEquals(2, fast)
        assertTrue(polls.busy("B"))
        polls.cancel("B")
        assertFalse(polls.any())
    }

    // The phone moves off LAN while task or thread details are open.
    @Test fun readOnlyDetailsUseTheLastWorkingPathThenFallbackExactlyOnce() = runBlocking {
        for (method in listOf("overview", "task", "thread")) {
            val attempts = mutableListOf<String>()
            val result = readAcrossRoutes(peer("A"), primary, method, { error("Discovery should not run") }) {
                attempts += it
                if (it == primary) throw IOException("LAN gone")
                "ok"
            }
            assertEquals(listOf(primary, tail), attempts)
            assertEquals(tail to "ok", result)
            attempts.clear()
            val found = readAcrossRoutes(peer("A"), result.first, method, { recovered }) {
                attempts += it
                if (it != recovered) throw IOException("offline")
                true
            }
            assertEquals(listOf(tail, primary, recovered), attempts)
            assertEquals(recovered to true, found)
        }
    }

    @Test fun noRewriteOnDenialAndNoMutationEverUsesReadFailover() = runBlocking {
        for (op in listOf("decide", "send", "dispatch", "read", "disconnect", "pair")) {
            var sent = false
            val failure = runCatching {
                readAcrossRoutes(peer("A"), primary, op, { recovered }) { sent = true; "bad" }
            }.exceptionOrNull()
            assertTrue(failure is IllegalArgumentException)
            assertFalse(sent)
        }
        val attempts = mutableListOf<String>()
        val failure = runCatching {
            readAcrossRoutes<String>(peer("A"), primary, "task", { recovered }) {
                attempts += it
                throw ApiError("revoked", 401)
            }
        }.exceptionOrNull()
        assertTrue(failure is ApiError)
        assertEquals(listOf(primary), attempts)
    }

    @Test fun inaccessibleOrMismatchedDestinationsDoNotLoop() = runBlocking {
        var count = 0
        var discovery = 0
        val mismatch = runCatching {
            readAcrossRoutes<String>(peer("A"), primary, "task", { discovery++; primary }) {
                count++
                if (it == primary) throw SSLHandshakeException("unexpected peer")
                throw IOException("not reachable")
            }
        }.exceptionOrNull()
        assertTrue(mismatch is SSLHandshakeException)
        assertEquals(2, count)
        assertEquals(1, discovery)
        val timedOut = runCatching {
            readAcrossRoutes(peer("A"), primary, "thread", { null }, budgetMs = 25) { delay(1_000); "late" }
        }.exceptionOrNull()
        assertTrue(timedOut is SocketTimeoutException)
    }

    @Test fun notificationsFollowDeviceNotNameAndNeverRouteToRemovedOrRevokedPeers() {
        val a = Board(peer("A"))
        val b = Board(peer("B"))
        val tag = keyHash(b.peer.key)
        assertNotEquals(keyHash(a.peer.key), tag)
        assertEquals(b.peer.key, notificationScope(tag, listOf(a,b)))
        assertNull(notificationScope(tag, listOf(a)))
        assertNull(notificationScope(tag, listOf(a, b.copy(revoked = true))))
        assertNull(notificationScope(null, listOf(a, b)))
    }

    @Test fun staleOfflineViewAndRevocationNeverEnableOperations() {
        val current = Board(peer("A"), Overview(json()), updated = 1_000L)
        assertTrue(current.available)
        val offline = current.offline("离线", 2_000L)
        assertFalse(offline.available)
        assertNotNull(offline.data)
        assertNull(offline.offline("离线", 86_401_001L).data)
        assertNull(current.copy(revoked = true).offline("已撤销", 2_000L).data)
    }

    @Test fun adReceiptsRequireTheActualDecisionAndCompletionStatus() {
        fun answer(status: String?, agree: Boolean = true) = receipt(json("ok" to true, "status" to status), agree)
        assertEquals("广告调整已执行", answer("executed"))
        assertEquals("广告调整已批准，等待电脑执行", answer("desktop_pending"))
        assertEquals("已拒绝本次广告调整", answer("rejected", false))
        assertEquals("批准已提交", answer(null))
        assertEquals("已拒绝本次操作", answer(null, false))
        assertTrue(runCatching { answer("rejected") }.isFailure)
        assertTrue(runCatching { answer("executed", false) }.isFailure)
        assertTrue(runCatching { answer("unknown") }.isFailure)
    }
}
