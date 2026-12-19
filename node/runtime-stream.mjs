export function encodeSse(event, data) {
  const name = String(event || "message").replace(/[\r\n]/g, "");
  const payload = typeof data === "string" ? data : JSON.stringify(data ?? {});
  return `event: ${name}\ndata: ${payload}\n\n`;
}

export class LiveStreamRegistry {
  constructor({ retentionMs = 10 * 60 * 1000, heartbeatMs = 15_000 } = {}) {
    this.retentionMs = retentionMs;
    this.heartbeatMs = heartbeatMs;
    this.streams = new Map();
  }

  create(sessionId, taskId) {
    const key = String(sessionId);
    const stream = {
      session_id: key,
      task_id: String(taskId),
      started_ms: Date.now(),
      ended_ms: 0,
      running: true,
      seq: 0,
      events: [],
      subscribers: new Set(),
      cleanupTimer: null,
    };
    const previous = this.streams.get(key);
    if (previous?.cleanupTimer) clearTimeout(previous.cleanupTimer);
    this.streams.set(key, stream);
    return stream;
  }

  get(sessionId) {
    return this.streams.get(String(sessionId)) || null;
  }

  runningIds() {
    return [...this.streams.values()].filter((stream) => stream.running).map((stream) => stream.session_id);
  }

  publish(sessionId, event, data = {}) {
    const stream = this.get(sessionId);
    if (!stream) return null;
    stream.seq += 1;
    const payload = {
      ...(data && typeof data === "object" && !Array.isArray(data) ? data : { value: data }),
      session_id: stream.session_id,
      task_id: stream.task_id,
      seq: stream.seq,
    };
    const frame = { seq: stream.seq, event: String(event || "message"), data: payload };
    stream.events.push(frame);
    if (stream.events.length > 2000) stream.events.splice(0, stream.events.length - 2000);
    for (const subscriber of [...stream.subscribers]) {
      try {
        subscriber.response.write(encodeSse(frame.event, frame.data));
      } catch {
        this._removeSubscriber(stream, subscriber);
      }
    }
    return frame;
  }

  end(sessionId) {
    const stream = this.get(sessionId);
    if (!stream || !stream.running) return;
    stream.running = false;
    stream.ended_ms = Date.now();
    for (const subscriber of [...stream.subscribers]) {
      this._removeSubscriber(stream, subscriber, true);
    }
    stream.cleanupTimer = setTimeout(() => {
      const current = this.streams.get(stream.session_id);
      if (current === stream && !stream.running) this.streams.delete(stream.session_id);
    }, this.retentionMs);
    stream.cleanupTimer.unref?.();
  }

  _removeSubscriber(stream, subscriber, finish = false) {
    if (!stream.subscribers.delete(subscriber)) return;
    if (subscriber.heartbeat) clearInterval(subscriber.heartbeat);
    if (finish && !subscriber.response.writableEnded) {
      try { subscriber.response.end(); } catch {}
    }
  }

  subscribe(sessionId, response, { from = 0 } = {}) {
    const stream = this.get(sessionId);
    if (!stream) return false;
    response.writeHead(200, {
      "cache-control": "no-cache, no-store",
      "connection": "keep-alive",
      "content-type": "text/event-stream; charset=utf-8",
      "x-accel-buffering": "no",
    });
    response.write(": connected\n\n");
    const subscriber = { response, heartbeat: null };
    stream.subscribers.add(subscriber);
    for (const frame of stream.events) {
      if (frame.seq > Math.max(0, Number(from) || 0)) response.write(encodeSse(frame.event, frame.data));
    }
    subscriber.heartbeat = setInterval(() => {
      if (response.writableEnded || response.destroyed) {
        this._removeSubscriber(stream, subscriber);
        return;
      }
      try { response.write(": heartbeat\n\n"); } catch { this._removeSubscriber(stream, subscriber); }
    }, this.heartbeatMs);
    subscriber.heartbeat.unref?.();
    const remove = () => this._removeSubscriber(stream, subscriber);
    response.once("close", remove);
    response.once("error", remove);
    if (!stream.running) this._removeSubscriber(stream, subscriber, true);
    return true;
  }

  close() {
    for (const stream of this.streams.values()) {
      if (stream.cleanupTimer) clearTimeout(stream.cleanupTimer);
      stream.running = false;
      for (const subscriber of [...stream.subscribers]) this._removeSubscriber(stream, subscriber, true);
    }
    this.streams.clear();
  }
}
