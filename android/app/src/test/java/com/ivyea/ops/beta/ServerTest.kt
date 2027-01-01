package com.ivyea.ops.beta

import org.junit.Assert.*
import org.junit.Test

class ServerTest {
    @Test fun addressOnlyFromWeb() {
        val origin = "https://ops.example.net"
        for (path in listOf("", "/", "/devices", "/devices/", "/devices?pair=1", "/devices?pair=1&alerts=1"))
            assertEquals(origin,serverOrigin(origin + path, true))
        assertEquals(origin,serverOrigin("ops.example.net:443"))
        assertEquals("https://192.168.2.8:8443",serverOrigin("192.168.2.8:8443"))
        for (s in listOf("http://ops.example.net","ops.example.net","https://127.0.0.1",
            "https://user:pw@ops.example.net","https://0.0.0.0",origin + "/login",
            origin + "/devices#private", origin + "/devices?code=value",origin + "/devices?pair=1&next=other",
            origin + "/%64evices", "javascript:alert(1)", origin + "/devices/../other"))
            assertTrue(s,runCatching { serverOrigin(s,true) }.isFailure)
    }
    @Test fun serverCredentialsNeverBecomeAPairingToken() {
        val origin = "https://ops.example.net"
        val peer = Peer(java.util.UUID.randomUUID().toString(),"办公室",origin,"server","2".repeat(64),
            "ivyea_ops_session=" + "t".repeat(48),false,serverUser = "tester")
        val next = Peer.from(peer.data()).edit("备用",origin)
        assertTrue(next.server && next.canMark && !next.write)
        assertEquals(peer.key,next.key)
        assertTrue(runCatching { next.edit("other","https://other.example.org") }.isFailure)
        assertTrue(runCatching { Peer.from(peer.data().put("pin","different")) }.isFailure)
        assertTrue(runCatching { Peer.from(peer.data().put("token","invalid")) }.isFailure)
        assertTrue(runCatching { PairCode.parse(peer.data().toString()) }.isFailure)
    }
}
