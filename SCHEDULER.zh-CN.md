# 本地任务调度器 · 第 2 阶段

[English](SCHEDULER.md) · Windows / Linux，Python 3.10 以上，仅标准库。每个工作目录只允许一个调度器。只运行随附的自有合成任务。不会联网、扫描系统进程、读取凭据或控制外部产品。

## 开始演示

从可信的 Agent_Control_Room 源码根目录执行。使用新的、路径较短的私有本地同级目录。Linux 可将 python 换成 python3。第一行运行测试，其中包含真实合成子进程。

```sh
python -B -m unittest discover -v
mkdir ../scheduler-demo
cd ../scheduler-demo
python -I -S -B ../Agent_Control_Room/scheduler.py init
python -I -S -B ../Agent_Control_Room/scheduler.py plan
```

init 只创建一次 scheduler-home/jobs.json。仅编辑这份清单。plan 只校验和展示。确认全部任务后，把最后一行的 SHA-256 摘要替换到下面的 DIGEST。空格或换行改变后也要重新核对。摘要能发现字节变化，不能认证作者。只有显式 run 才启动任务。不要把外部数据接到标准输入，输入结束不会取消已授权的批次。

```sh
python -I -S -B ../Agent_Control_Room/scheduler.py run DIGEST
```

alpha 和 beta 并行约 8 秒。看到 alpha running 后输入 `pause alpha`，等待 `alpha paused`，再输入 `resume alpha`。输入 `status` 查看实时状态。两项都成功后才运行 join，再执行 report。第二次明确授权运行时可尝试 `cancel beta` 或 `cancel join`，后续依赖会被阻断。beta 拒绝暂停。Ctrl+C 请求退出。全部成功返回 0，未全部完成或拒绝执行通常返回 1，处理到中断返回 130。工作进程的 0、7、20、124 分别表示成功、合成失败、响应停止、内部超时，强制退出码因平台而异。

在同一演示目录另开终端，用 run 输出的第一行完整值替换 RUN，保留 run- 前缀。查看命令没有控制权限。生成的 board.html 可直接本地打开。

```sh
python -I -S -B ../Agent_Control_Room/scheduler.py status RUN
python -I -S -B ../Agent_Control_Room/scheduler.py log RUN alpha
python -B ../Agent_Control_Room/dashboard.py --once --input scheduler-home/RUN/project_status.json --output board.html
```

从演示目录进入存储目录，用独立保存的最终摘要替换 HASH，复验封存包。

```sh
cd scheduler-home
python -I -S -B -c "import sys,runpy;sys.path.insert(0,'../../Agent_Control_Room');runpy.run_module('evidence',run_name='__main__')" --store RUN verify --bundle HASH
```

## 登记与控制

清单是最多 16384 字节的 UTF-8 JSON，字段严格按 scheduler.example.json。concurrency 并行上限 1–4，budget 总份额 1–16，jobs 共 1–12 项。ID 匹配 [a-z][a-z0-9_-]{0,23} 且排除设备名。needs 是无重复的已登记 ID 数组，依赖禁止成环。units 为 1 至总预算之间的整数。按清单顺序启动能满足约束的就绪任务，暂停或确认不明仍占用名额和份额。预算仅用于调度准入，不限制实际 CPU、内存，也不跨工作目录协调。

adapter 只接受 synthetic。argv 固定为两个整数，第一项是 1–300 步，每步约 0.1 秒，第二项是退出码 0 或 7。timeout 为 1–30 秒，按单调时钟轮询，暂停计时，文件操作和退出清理可能延迟。resume 必须是布尔值。启用后最多四轮暂停与恢复，每轮使用独立请求和确认目录。工作进程在步与步之间或首步前确认。两秒内未确认即标为未知，此时只能取消或等退出。仅同一子进程可恢复。工作进程另有从自身启动算起的超时加两秒保护。取消先创建 stop 目录，等 350 毫秒仍未退出才通过持有的 Popen 句柄终止并回收。不会根据保存的 PID 发信号，也不管理进程树。合成任务输出行数有上限，丢弃标准错误，不传递应用环境变量。

未来只读适配器可把观察结果映射到 v1 的 producer、run_id、observed_at、status、可选进度和原始 TTL。当前不支持 Dot、Grok、Codex 或 Gemini 的启动或控制。外部 JSON、证据和心跳都不能进入调度决策。

## 证据与故障恢复

每批独立创建 v1 存储目录。data_version 保存清单摘要。只在状态变化时记录真实观测，不推测进度。排队和确认暂停映射为 waiting，等待暂停确认仍为 running，等待恢复确认为 unknown，取消和依赖阻断为 stopped，超时为 failed。详情和退出码见 conclusion 或 failure_reason。活动观测 30 秒过期，长时间排队也可能过期，读取不刷新时间。独立 status 立即将无法确认的活动状态显示为 unknown。已有看板快照保留原时间，直到 TTL 过期。不会接管、重试或自动重跑。

源码、Python、父目录和 Windows 访问权限均须可信。POSIX 下 scheduler-home 仅限属主，jobs.json 归本人且其他人不可写。禁止共享写入、网络挂载、途中替换路径或同账号恶意写入。链接检查无法防御已失控的父目录。命令行是授权入口，内部 Python 接口只供可信代码使用。不要公开运行目录。

崩溃后工作进程可能短暂存活。确认原调度器已退出并等待子任务自身超时后再开新批次。保留原件并核对独立摘要。确认无人写入后，才可移除遗留的空 scheduler-home/supervisor.lock，或改用全新私有目录。旧批次不动。证据损坏与 writer.lock 的处理见 EVIDENCE.md。单文件原子替换不保证跨文件事务和断电持久性。重新运行必须显式授权，每次生成新的随机 ID。

控制台每行最多80字节（不含换行），仅接受ASCII。超长、非ASCII或格式错误整行拒绝，不解析截断前缀；操作名和任务ID之间只允许一个空格。
