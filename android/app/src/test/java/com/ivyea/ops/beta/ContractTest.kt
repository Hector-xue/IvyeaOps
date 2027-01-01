package com.ivyea.ops.beta

import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test
import java.util.Base64

class ContractTest {
    private val pin = Base64.getEncoder().encodeToString(ByteArray(32))
    private fun code() = json("v" to 1, "url" to "https://192.168.1.2:48631", "pin" to pin,
        "secret" to "abcdefghijklmnopqrstuvwxyz", "name" to "电脑", "write" to true)
    private fun validRecord() = json("id" to "a", "token" to "01234567890123456789", "site" to "primary",
        "name" to "电脑", "write" to true)
    @Test fun pairingRejectsUnexpectedAuthorityOrSecret() {
        val item = code()
        assertEquals("https://192.168.1.2:48631", PairCode.parse(item.toString()).url)
        assertEquals("https://office.example.org:48631", address("office.example.org:48631"))
        listOf("http://192.168.1.2", "https://a:b@c/", "https://a#b", "https://a?b", "https://a/api",
            "https://127.0.0.1", "https://host:00080", "https://host:0", "https://0.0.0.0", "https://host:65536",
            "https://host/../", "https://127.1", "https://localhost", "https://host:80\\extra", "https://012.0.0.1").forEach {
            assertTrue(it, runCatching { PairCode.parse(code().put("url", it).toString()) }.isFailure)
        }
        listOf("pin" to "broken", "secret" to "bad", "write" to "true", "v" to 2).forEach { (k, value) ->
            assertTrue(k, runCatching { PairCode.parse(code().put(k, value).toString()) }.isFailure)
        }
    }
    @Test fun noSilentGrantUpgradeAndPinnedAddressEdit() {
        val peer = Peer.from(validRecord(), PairCode.parse(code().toString()))
        val next = peer.edit("新地址", "https://100.85.2.3:48631")
        assertEquals(peer.pin, next.pin)
        assertEquals(peer.key, next.key)
        assertEquals(peer.token, Peer.from(next.data()).token)
        assertTrue(runCatching { Peer.from(validRecord(), PairCode.parse(code().put("write", false).toString())) }.isFailure)
    }
    @Test fun discoveryRequiresPrivateOrTailnetAddress() {
        assertTrue(privateV4(byteArrayOf(100, 64, 0, 1)))
        assertTrue(privateV4(byteArrayOf(100, 127, 0, 1)))
        assertFalse(privateV4(byteArrayOf(100, 63, 0, 1)))
        assertFalse(privateV4(byteArrayOf(100, -128, 0, 1)))
        assertFalse(privateV4(byteArrayOf(8, 8, 8, 8)))
        assertFalse(privateV4(byteArrayOf(127, 0, 0, 1)))
        assertTrue(privateV4(byteArrayOf(10, 0, 1, 3)))
    }
    @Test fun fallbackRoutesArePrivateAndSurviveStorage() {
        val privateAddress = "https://192.168.2.12:48631"
        val tail = "https://100.83.7.5:48631"
        val item = code().put("routes", JSONArray(listOf(privateAddress, tail, privateAddress)))
        val peer = Peer.from(validRecord(), PairCode.parse(item.toString()))
        assertEquals(listOf(tail, privateAddress), Peer.from(peer.data()).routes)
        for (bad in listOf("https://8.8.8.8:444", "http://192.168.1.1", "https://other.example", "https://127.0.0.1")) {
            assertTrue(runCatching {
                PairCode.parse(code().put("routes", JSONArray(listOf(bad))).toString())
            }.isFailure)
        }
    }
    @Test fun expiryOfflineAndLockedNode() {
        val expired = Approval(json("id" to "s", "expires" to "2020-01-01T00:00:00Z"))
        assertFalse(expired.valid(1700000000000))
        assertFalse(Approval(json("id" to "s", "expires" to "bad-time")).valid(1700000000000))
        val n = Node(json("id" to "n", "online" to true, "locked" to true,
            "types" to JSONArray(listOf("desk.ping", "desk.goal"))))
        assertFalse(n.supports("desk.goal"))
        assertTrue(n.supports("desk.ping"))
        val o = Overview(json("tasks" to JSONArray().put(json("id" to "task", "status" to "waiting")),
            "messages" to JSONArray().put(json("id" to "msg", "read" to true))))
        assertEquals(setOf("t:task:"), o.alerts())
        assertFalse(Board(Peer.from(validRecord(), PairCode.parse(code().toString())), o, "离线").available)
    }
    @Test fun readOnlyCallsFailBeforeNetwork() {
        val peer = Peer.from(validRecord().put("write", false), PairCode.parse(code().put("write", false).toString()))
        for (method in listOf("read", "send", "dispatch", "decide")) {
            assertTrue(runCatching { Wire.invoke(peer, method) }.exceptionOrNull() is ApiError)
        }
        assertTrue(runCatching { Wire.invoke(peer, "proxy") }.exceptionOrNull() is IllegalArgumentException)
    }
}
