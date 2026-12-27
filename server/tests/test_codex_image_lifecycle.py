"""本地协议替身。保留真实 CliRun 管道与子进程，不需要登录或请求服务。"""
import asyncio
import os
import sys
import unittest
from unittest.mock import patch

from app.services.agent_backends import cli_stream, codex_images
from app.services.agent_backends.protocol import AgentError


class ImageLifecycle(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, mode):
        script = """
import json, sys, time
mode = sys.argv[1]
sys.stdin.readline()
if mode == 'eof':
    sys.exit(0)
if mode == 'error':
    print(json.dumps({'error': 'unauthenticated'}), flush=True)
if mode == 'success':
    for n, data in enumerate([{}, {'account': {'type':'chatgpt'}},
                              {'modelProvider':'openai','thread':{'id':'test01'}},
                              {'turn':{'id':'one'}}], 1):
        print(json.dumps({'id':n,'result':data}), flush=True)
    print(json.dumps({'method':'item/completed','params':{'threadId':'test01','turnId':'one',
          'item':{'type':'imageGeneration','result':'YWJj'}}}), flush=True)
time.sleep(30)
"""
        runs = []

        def create(agent, label, argv, **kwargs):
            self.assertEqual(argv[1], "app-server")
            run = cli_stream.CliRun(agent, label, [sys.executable, "-c", script, mode], **kwargs)
            runs.append(run)
            return run

        with patch.object(codex_images, "CliRun", create), patch.object(
            cli_stream, "_kill_tree", wraps=cli_stream._kill_tree
        ) as stop:
            task = asyncio.create_task(codex_images.generate(sys.executable, "test", "auto", [b"ref"], ""))
            if mode == "cancel":
                for _ in range(500):
                    if runs and runs[0].stdin_open():
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(runs[0].stdin_open())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            elif mode == "success":
                self.assertEqual(await asyncio.wait_for(task, 10), b"abc")
            else:
                with self.assertRaises(AgentError):
                    await asyncio.wait_for(task, 10)
            self.assertEqual(len(runs), 1)
            run = runs[0]
            self.assertIsNotNone(run.returncode)
            self.assertEqual(run.returncode, run._proc.returncode)
            self.assertFalse(run.stdin_open())
            self.assertTrue(run._proc.stdout.at_eof() and run._proc.stderr.at_eof())
            self.assertFalse(os.path.exists(run.cwd))
            self.assertEqual(stop.call_count, 0 if mode == "eof" else 1)

    async def test_result_before_process_exits(self):
        await self.exercise("success")

    async def test_error(self):
        await self.exercise("error")

    async def test_cancel(self):
        await self.exercise("cancel")

    async def test_eof(self):
        await self.exercise("eof")
