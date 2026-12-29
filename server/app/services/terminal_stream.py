"""UTF-8 output framing shared by terminal readers. The ring preserves exact transport bytes."""
import asyncio
import codecs
import logging
import time
from typing import AsyncIterator


async def decoded_output(session, queue) -> AsyncIterator[str]:
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    while not session.closed:
        chunk = await queue.get()
        if chunk:
            session.last_io_at = time.time()
            session.append_ring(chunk)
        # A read or timer flush may land inside a multi-byte character.
        text = decoder.decode(chunk, final=not chunk)
        if text:
            session.pending_persist.extend(text.encode("utf-8"))
            yield text
        if not chunk:
            break


async def close_session(session, reason, finish):
    """Join duplicate stops and finish the queue reader before its FD can be reused."""
    if session.closing_task is None:
        if session.closed and reason != "runaway":
            # The natural EOF path already owns the FD, or the circuit breaker
            # has scheduled its own close.
            return
        session.closed = True

        async def drain():
            task = session.reader_task
            if task is not None:
                # remove_reader alone never wakes a coroutine blocked on queue.get().
                # The reader's finally flushes buffered text while the session is
                # still in the pool. _on_exit observes closed and skips a second close.
                task.cancel()
                result, = await asyncio.gather(task, return_exceptions=True)
                if isinstance(result, Exception):
                    logging.getLogger(__name__).warning("terminal reader failed on close", exc_info=result)
            await finish(session, reason)

        session.closing_task = asyncio.create_task(drain())
    await asyncio.shield(session.closing_task)
