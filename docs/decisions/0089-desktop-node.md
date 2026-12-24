# 0089 · 电脑节点独立鉴权，派单和确认分开

2026-12-20

工作台在服务器上，店铺登录在本机。节点发起 HTTPS 长轮询，不需要暴露电脑端口。管理员从系统配置添加电脑，令牌只显示一次，数据库只留摘要。节点接口仅接受独立 Bearer 令牌。管理端沿用登录、管理员权限和来源检查。给智能体开放的派单是 R3，签发令牌与决定关键步骤只给人。登记名称同时补入收件箱界面。

任务、步骤和批准决定落地到数据目录的 desk.sqlite3。领单、状态转换、吊销与确认使用短事务，长轮询不持锁等待。领取了还没开始的任务重连时可以重新排队。锁屏挂起后只恢复无操作记录的任务。提交意图已经记录时出现通信问题，需要先核对结果。等待确认按截止时间拒绝，旧决定不能再给后续步骤用。断网或电脑已经关闭时，取消不能撤销已经送入操作系统的动作。

工作台只收已登记的任务类型与字段。目标页面、按钮和允许的本机动作由 IvyeaAgent 独立判断。远程同意后，本机仍须核对窗口和控件，批准仅限当次动作。演练不会改变输入框，也不能据此承诺整个任务能完成。

验证时在同级目录检出配套的 IvyeaAgent，运行 `python3 -m pytest tests/test_desk.py tests/test_desk_agent.py`。前端在 client 下启动 `node_modules/.bin/vite --config vite.harness.config.ts --port 5217`，再运行 `python3 -m pytest harness/test_digital_employee.py`。Windows 驱动与店铺实测见 [IvyeaAgent 节点说明](https://github.com/Hector-xue/ivyea-agent/blob/main/docs/DESK.md)。
