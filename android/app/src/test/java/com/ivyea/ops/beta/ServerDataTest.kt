package com.ivyea.ops.beta

import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test

class ServerDataTest {
    private val employee = json("role" to "user", "permissions" to JSONArray())
    private val admin = json("role" to "admin")
    private fun checkFailure(code: Int, block: () -> Unit) {
        val error = runCatching(block).exceptionOrNull()
        assertEquals(code, (error as? ApiError)?.status)
    }

    @Test fun limitedAccountNeverContactsAdministrativeOrAgentSources() {
        val data = ServerData { path, body ->
            assertNull(body)
            when (path) {
                "/auth/me" -> employee
                "/inbox" -> json("items" to JSONArray().put(json("id" to "ticket:abc", "kind" to "ticket",
                    "body" to "secret=not-for-display Authorization: Bearer hidden-credential", "ts" to 1700000000)))
                "/home/watch-snapshots" -> JSONArray().put(json("ts" to 8, "metrics" to json("price" to 10)))
                else -> throw AssertionError(path)
            }
        }
        val response = data.invoke("overview", json())
        val overview = Overview(response)
        assertEquals("1", overview.metrics.last().value)
        assertEquals("", overview.messages.single().taskId)
        assertEquals("2023-11-14T22:13:20Z", overview.messages.single().time)
        assertFalse(response.toString().contains("not-for-display"))
        assertFalse(response.toString().contains("hidden-credential"))
        for (method in listOf("task", "send", "thread", "decide", "dispatch"))
            checkFailure(403) { data.invoke(method, json("id" to "desk:one")) }
    }

    @Test fun limitedMutationRequiresANonStickyInboxItem() {
        var count = 0
        val data = ServerData { path, body ->
            when (path) {
                "/auth/me" -> employee
                "/inbox" -> json("items" to JSONArray().put(json("id" to "a", "sticky" to true))
                    .put(json("id" to "b", "read" to true)).put(json("id" to "c", "sticky" to false)))
                "/inbox/read" -> {
                    assertEquals(listOf("c"), requireNotNull(body).strings("ids"))
                    count++
                    json("ok" to true)
                }
                else -> throw AssertionError(path)
            }
        }
        for (id in listOf("a","other")) checkFailure(409) { data.invoke("read", json("id" to id)) }
        for (id in listOf("b","c")) assertTrue(data.invoke("read", json("id" to id)).getBoolean("ok"))
        assertEquals(1, count)
    }

    @Test fun adminPartialDataKeepsZeroSeparateAndNeverOffersApprovalActions() {
        val request = json("session_id" to "s", "request_id" to "x", "title" to "测试", "op_type" to "工具")
        val data = ServerData { path, body ->
            assertNull(body)
            when (path) {
                "/auth/me" -> admin
                "/ivyea-agent/console/approvals/pending" -> json("approvals" to JSONArray().put(request))
                "/desk" -> json("nodes" to JSONArray().put(json("id" to "node", "online" to true)),
                    "tasks" to JSONArray().put(json("id" to "t", "status" to "running")))
                "/bi/overview?source=api&compare=false" -> json("quality" to "complete", "start" to "2026-02-01",
                    "end" to "2026-02-02", "days" to 2, "complete_days" to 2, "currency" to "USD",
                    "totals" to json("amount" to 0))
                else -> throw ApiError("sensitive error", 503)
            }
        }
        val raw = data.invoke("overview", json())
        val result = Overview(raw)
        assertFalse(raw.toString().contains("sensitive error"))
        assertTrue(result.warnings.isNotEmpty())
        assertTrue(result.nodes.single().online)
        assertEquals("0 USD", result.metrics.single().value)
        assertEquals("agent:x", result.tasks.first().id)
        val task = Task(data.invoke("task", json("id" to "agent:x")))
        assertTrue(task.approvals.isEmpty())
        assertTrue(task.detail.contains("原工作台"))
        assertEquals("waiting",task.status)
        checkFailure(400) { data.invoke("task", json("id" to "bot:../profile")) }
    }

    @Test fun expirationCannotBecomePartialSuccess() {
        val data = ServerData { path, _ -> when (path) {
            "/auth/me" -> admin
            "/inbox" -> json("items" to JSONArray())
            else -> throw ApiError("login", 401)
        } }
        checkFailure(401) { data.invoke("overview", json()) }
    }

    @Test fun historyAndSendAlwaysCheckSessionAccessAndPlanMode() {
        var granted = false
        var checked = 0
        val data = ServerData { path, body -> when (path) {
            "/auth/me" -> admin
            "/ivyea-agent/console/sessions/demo/approvals" -> {
                if (!granted) throw ApiError("forbidden", 403)
                checked++
                json("ok" to true)
            }
            "/ivyea-agent/chat/sessions/demo?turns=40" -> json("session" to json(
                "id" to "demo", "messages" to JSONArray()
                    .put(json("role" to "tool", "content" to "private"))
                    .put(json("role" to "user", "content" to "问题"))))
            "/ivyea-agent/chat/stream" -> {
                val post = requireNotNull(body)
                assertTrue(post.getBoolean("plan_mode"))
                assertEquals("none", post.string("approval"))
                assertEquals("demo", post.string("session_id"))
                json("id" to "demo", "text" to "好的")
            }
            else -> throw AssertionError(path)
        } }
        val input = json("id" to "demo", "text" to "测试")
        for (method in listOf("send", "thread")) checkFailure(403) { data.invoke(method, input) }
        granted = true
        assertEquals("问题", data.invoke("thread", input).list("items", ::Line).single().text)
        assertEquals("好的", data.invoke("send", input).string("text"))
        assertEquals(2, checked)
    }

    @Test fun streamRequiresMatchingCompleteAnswer() {
        val start = "event: start\r\ndata: {\"session_id\":\"demo\"}\r\n\r\n"
        val body = "event: token\ndata: old\n\nevent: answer_reset\n\nevent: token\ndata: \"答\"\n\n" +
            "event: token\ndata: {\"text\":\"案\"}\n\n"
        val end = "event: final\ndata: {\"ok\":true}\n\n"
        val reply = serverAnswer(start + body + end,"")
        assertEquals("答案", reply.string("text"))
        assertEquals("demo", reply.string("id"))
        assertTrue(runCatching { serverAnswer(start + body + end, "other") }.isFailure)
        assertTrue(runCatching { serverAnswer(start + body, "") }.isFailure)
        assertTrue(runCatching { serverAnswer(start + body + "event: error\n\n", "") }.isFailure)
        assertTrue(runCatching { serverAnswer(start + body + end.replace("true","false"), "") }.isFailure)
    }
}
