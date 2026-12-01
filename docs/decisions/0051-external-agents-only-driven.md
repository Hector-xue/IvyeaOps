# 0051 外部智能体只列有驱动的

日期：2026-12-01

## 背景
从 claudecodeui 移植时把八家智能体、MCP 管理、插件、GitHub 导入的界面都带了过来，后端只做了四家驱动。
没驱动的发消息没有回音，MCP 添加回「成功」但没存，插件和导入必定报错，登录终端开在不存在的目录里。

## 决策
只列 Claude Code、Codex、Hermes、IvyeaAgent。状态、版本、登录由 `agents/overview.py` 真实探测；
缺什么就在那张卡上给什么按钮。MCP 改为只读清单（读各家自己的配置文件，值不出本机）。

## 理由
看起来能用、实际没用，比没有更糟。MCP 的增删各家命令行已有，再写一份要跟着各家格式漂移。

## 后果
新接一家要同时加驱动、`overview.DRIVEN` 和 `client/src/agents/constants/providers.ts`。
老会话里的四家标识和类型保留，历史记录仍能打开。
