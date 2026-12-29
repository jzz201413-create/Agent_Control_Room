# Agent Control Room · 多智能体总控台

面向 Dot、Grok bot 等多智能体 AI 助手、独立代理与人工操作者的本地多任务状态看板。当前版本不代表已接入上述产品。用统一卡片呈现任务状态、已测量进度、最近结果和下一步。绿色动效只代表**有效期内的生产者心跳**，不是 CPU 正在计算的证明，更不代表研究成功。

[English](README.md) · [JSON 状态格式](schema/status.schema.json)

![Synthetic demo](examples/demo.png)

Python 3.10+，零第三方依赖，无需服务器或账号。
```bash
python dashboard.py --demo --lang zh
```
浏览器打开 dashboard.html，即可看到明确标注的合成演示。Ctrl+C 停止。渲染器或心跳过期时，运行/等待状态变为未知；不虚构进度百分比。

Windows PowerShell：`py -3 dashboard.py --demo --lang zh`，然后 `Start-Process .\dashboard.html`。
Linux：`python3 dashboard.py --demo --lang zh`，从文件管理器打开 dashboard.html。核心适用两个系统。可选 `--resources` 读取磁盘和逻辑处理器数；Windows 内存和负载若无可靠适配则显示未知。

多智能体接入方式：各代理或其可信监督程序提供版本化 JSON 状态，由可信单一汇总程序原子写入快照。当前 MVP 仅登记、监控任务，不直接控制各平台，不终止任意进程；后续可添加带身份校验、明确授权及审计日志的自有任务控制适配器。没有内置 Dot/Grok 专用连接器。

真实项目：使用 examples/project_status.json 格式，由独立、可信的生产者核验真实状态后原子写入本机 JSON；不刷新未经核验的时间戳。单一汇总生产者避免文件覆盖冲突。运行 `python dashboard.py --input project_status.json --output dashboard.html --lang zh`。真实运行状态不依赖任务名称、路径或 PID 猜测。看板不会启动/终止任务，不扫描无关进程，不读取凭据，不开放网络端口。来源标签本身不构成认证；只有你信任的本机生产者才应写入。公开截图之前先检查项目文字是否包含隐私信息。

`python -m unittest discover -v` 运行单元测试。MIT 开源。欢迎提交可复现问题。

新版布局将活跃任务与历史及其他任务分区；心跳或渲染过期时，任务自动退出活跃区。本工具仍为只读、与供应商无关的界面。

图中十个任务及资源数值均为合成演示，并非真实工作站数据。
