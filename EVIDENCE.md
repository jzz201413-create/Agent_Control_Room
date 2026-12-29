# Evidence v1 · 研究证据协议

Python 3.10+ standard library. Run in Agent_Control_Room with a fresh local directory name. The first command imports two included **synthetic** exports, verifies a sealed bundle and creates evidence-store/project_status.json. The last command uses the unchanged dashboard. For another run put `--store another` before each evidence subcommand and adjust the dashboard input.

在 Agent_Control_Room 根目录执行。首条命令读取随附的两份公开合成导出，生成并验证证据包，输出看板快照。全程离线。重复演示时在各子命令前加 `--store another`，并相应修改看板输入目录。

```sh
python -B -m evidence demo
python -B -m evidence verify --expect c3c044cfda334fc660ac8778f98b0b0bcdc7df403cc3c718a23750ddc1903183
python -B -m evidence verify --bundle c3c044cfda334fc660ac8778f98b0b0bcdc7df403cc3c718a23750ddc1903183
python -B -m evidence project-snapshot
python -B dashboard.py --once --input evidence-store/project_status.json --output demo-evidence.html
python -B -m unittest discover -v
```

## Write and replay · 写入与重放

Copy evidence/example.json into the working directory as event.json. Supply your own original UTC observation, identifiers and measurements for new events. Each emit prints the event hash. Bundle prints the full log digest D. Keep D separately. Use `verify --expect D` on the current log or `verify --bundle D` on the sealed copy. Replay the sealed copy with `project-snapshot --bundle D`. Use a separate store for historical projections if you need to preserve the current snapshot.

将 evidence/example.json 复制到根目录并命名 event.json。新增事件需填写独立 ID 和原始 UTC 观测时间。emit 输出单条哈希，bundle 输出整包摘要 D，须另存。verify --expect D 核验当前日志，verify --bundle D 核验历史包，project-snapshot --bundle D 用历史包替换投影。需要保留当前快照时分目录操作。

```sh
python -B -m evidence --store research emit event.json
python -B -m evidence --store research verify
python -B -m evidence --store research bundle
python -B -m evidence --store research project-snapshot
```

## Export upstream · 公开上游导出

Use clean sibling checkouts of jzz201413-create/Quant_Platform at 853a5aa89ee1ec7a584b732df5f265afa57d3776 and jzz201413-create/Quant_Tutorial at 2438f620688096ee38a12a091f91b208d15a72a7. Confirm both with git rev-parse HEAD before importing. Import asserts these pins on the operator's authority. JSON alone cannot prove the revision. Imported comparisons explicitly carry source_provenance=operator_asserted; the bundled demo carries bundled_synthetic. Both labels appear in the projected result and neither means authenticated evidence. Preserve exact frozen JSON bytes. Use the upstream Python 3.12 environment with NumPy, scikit-learn and jsonschema only for export. From Agent_Control_Room in a POSIX shell run the following. Replace example dates with original export UTC times. Check both export exit codes before import.

在同级目录放置上述两个干净仓库，以 git rev-parse HEAD 核对版本。导入命令表示操作者确认这两个指定版本，程序不从 JSON 推断实际来源。导入对照显式记录 operator_asserted，内置演示记录 bundled_synthetic；投影显示来源未独立认证。冻结配置必须保留原始字节。仅导出需要上游依赖。以下示例用 POSIX shell 从看板根目录执行，先确认导出成功，时间换成实际导出 UTC 时间。

```sh
PYTHONPATH=../Quant_Platform/src python -B -X utf8 -m quant_platform.market_expert.tutorial.demo > market.json
python -B -X utf8 ../Quant_Tutorial/course.py --platform-root ../Quant_Platform --json --verify-replay > course.json
python -B -m evidence --store exported import market market.json market m1 2026-12-29T18:00:51Z
python -B -m evidence --store exported import course course.json course c1 2026-12-29T18:00:58Z
python -B -m evidence --store exported verify
python -B -m evidence --store exported bundle
python -B -m evidence --store exported project-snapshot
```

PowerShell 7.4+ replaces the first two commands with the following. For older shells use binary-preserving redirection in cmd.exe. Compare SHA256 of the original bytes with source_sha256. Compare data_version, comparison.registry_hash, profile hashes and snapshots across events. The course must report replay.equal true for a match. A mismatch is recorded as failed. Replay uses the same sample. Dependency changes may change digests.

PowerShell 7.4+ 用下列命令替换前两行，旧版本可用 cmd.exe 原样重定向。对原文件使用 Get-FileHash，与 source_sha256 比较，再核对两条事件的输入、注册表、配置及快照摘要。教程 replay.equal 为真才表示一致，不一致记录为失败。重复计算共用样本，依赖变化可能影响摘要。

```powershell
$env:PYTHONPATH='../Quant_Platform/src'
python -B -X utf8 -m quant_platform.market_expert.tutorial.demo > market.json
python -B -X utf8 ../Quant_Tutorial/course.py --platform-root ../Quant_Platform --json --verify-replay > course.json
```

## Wire format and limits · 格式与边界

- evidence/event.schema.json describes stored events. Omit sequence, previous_sha256 and sha256 on input. v1 uses printable nonblank text, integer counts, current ≤ total and UTC seconds. IDs are unique per log for events. Run ID fixes producer, kind and task. Time cannot decrease within a run. Last sequence wins. Missing progress stays null. Failed maps to stopped with reason. Future observations and expired active reports become unknown. Reprojection never refreshes observed_at or TTL.
- 输入省略自动生成的序号、前序摘要和自身摘要。事件 ID 在日志内唯一，同一运行的来源、类型和任务固定，观测时间不可倒退。以末条事件为准。无测量时进度为空，失败映射为停止并显示原因。未来时间和过期活动状态显示未知，重投影沿用原时间与有效期。
- Canonical UTF-8 without BOM, Python json.dumps with ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False. Sequence starts at 1. SHA256 covers the canonical event without sha256, excluding LF. First predecessor is 64 zeros. Each line ends in LF. An immutable-by-convention bundle is an exact copy of events.jsonl named D.jsonl including final LF. No raw attachments. Input ≤512000 bytes, event ≤16384 bytes, log ≤4 MiB, dashboard ≤100 runs and ≤512000 bytes.
- 规范 UTF-8 无 BOM，序号从 1 开始，首条前序为 64 个零。事件哈希排除自身摘要和换行。包为 events.jsonl 的逐字节副本，包名取整包含末尾 LF 的摘要。程序拒绝覆盖已有包，不含原始附件。输入、事件、日志及看板上限见上行。
- Trusted private local working directory only. Use simple ASCII file names. No shared or hostile writers, network mounts or directory swaps. One writer via exclusive writer.lock directory. Logical append rewrites the bounded log with same-directory fsync and replace. After interruption confirm no writer, preserve originals, verify against a separately kept digest, then remove only a stale empty lock. On corruption recover into a fresh store from a verified bundle. No automatic tail repair or power-loss guarantee. Project again after interrupted projection. A failed projection leaves the last good file in place.
- 仅在可信本地目录使用简单英文文件名。禁止并发替换目录、网络盘及不可信写入者。独占目录锁，逻辑追加采用同目录临时文件刷盘替换。中断后先确认写者退出、保留原件并对照独立摘要，再移除遗留空锁。损坏时从已验证包另行恢复，不自动修复或保证断电持久性。投影失败保留上次成功结果。
- Hashes check integrity only. Without an independent digest a valid prefix or rewritten chain may pass. No signatures, identity, research validity, CPU activity, investing or trading claims. No network, subprocesses or command evaluation in the module. Import selects fields. Manual text and published snapshots can expose secrets, so review before sharing.
- 哈希只校验完整性。缺少独立摘要时，截去完整尾行或整体重写可能通过。无签名、身份或真实进程保证。模块不联网、不执行命令，不提供投资建议或交易。适配器筛选字段，手填文本及快照发布前仍需人工审查。
