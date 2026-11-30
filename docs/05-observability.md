# 05 · 资源观测与配额计算

## 1. 观测对象和数据源

| 来源 | 内容 | 注意事项 |
|---|---|---|
| 原始 NVML | 物理总量/used/free/reserved、GPU utilization、温度、功耗、进程显存 | 不能受 HAMi 虚拟视图影响；不支持的字段显示 unknown |
| HAMi Cache | 设备 UUID、实际配额、已计入的显存/SM 统计、成员、限流开关等 | 按 Core 版本和 ABI 读取；不等同于全局物理观测 |
| Registry | 用户登记的配额、owner、状态、origin、Cache 路径 | Pending/Unknown 也须纳入预算 |
| procfs/cgroup/可选 Docker 元数据 | PID 映射、命令名、owner、容器 | 尽可能使用宿主机 PID + starttime；权限不足显示 unknown |

参考 KAI-resource-isolator 的 nvidia monitor 和 v0/v1 解析实现。先确认实际支持的 ABI、magic、结构大小、字段含义及版本；只读 mmap 或等价安全读取，验证文件长度及数组计数，处理并发写入和不一致快照，未知 ABI 不强行解析。运行时切换时保留对应 parser。不要直接依赖 K8s 容器枚举代码。首版只读取缓存，不在线修改上限、优先级或 utilization switch。

`Native` 仅表示有可靠证据未加载 HAMi 的原生进程；无法关联已登记 Slice 的进程统一标记 `Unmanaged`，不将未知 HAMi 进程误判为 Native。NVML 的进程显存可能缺失、MPS/图形进程归属可能复杂；PID 匹配不是唯一充分证据，进程可能重用 PID。已知 Slice 里未被 HAMi 控制的成员单独报告。不把 device utilization 当作可直接分摊的进程 SM 用量。

## 2. 指标与口径

每张物理 GPU 单独计算；跨卡 Slice 在每卡只计自己的配额一次，不按进程数重复累计。

| 指标 | 定义 |
|---|---|
| Physical Total / Used / Free | 驱动实际报告物理容量、使用与剩余（bytes） |
| Registered Quota | Pending、Active、Unknown 的逐卡显存登记总和 |
| Slice Accounted Used | HAMi 在对应共享统计域中已计入的显存 |
| Slice Physical Used | NVML 可归属于该 Slice 的物理进程显存（独立字段） |
| Unconsumed Quota | 每个 Slice 配额减已兑现/已计入部分的非负差，再求和 |
| Unmanaged Used | 未关联受管 Slice 的进程实际显存；不等于其未来需求 |
| Allocation Headroom | 保守估算当前还能登记多少显存预算，可为负值 |
| Registered Compute Caps | 有限算力上限之和；不限任务数量另列 |
| Scope / Quality | node 或 local；fresh/stale/partial/unknown，附采集时间 |

在统计口径已核验、Slice 成员身份可可靠匹配时：

```text
F = NVML 物理 Free（已反映 Native/未受管占用和已报告驱动开销）
Q_i = 第 i 个 Slice 在该 GPU 上的登记上限
U_i = 同一口径下已兑现/已计入的显存（经过核验的估计）
R = 管理员设置的额外安全余量（默认建议 1 GiB，可配置）
Unconsumed = sum(max(0, Q_i - U_i))
Headroom = F - Unconsumed - R
```

避免将 Native 实际占用再从 F 中扣除，否则重复计算。安全余量 R 不是驱动已报告的 reserved，不重复扣除后者。默认 1 GiB 是实现建议而非 HAMi 固有值，用户可按设备/负载调整；真实阈值由测试确定。

`U_i` 必须与配额和物理 free 相容；不能直接把未经核对的 HAMi bytes 与 NVML bytes 混加。身份映射或统计口径不明时，以 0 作为该 Slice 已兑现部分的保守下界（可能重复预留，标记 conservative），或输出 unknown。未知外部 Cache、物理采集失败或 stale 时，不声称全局准入可靠。无可用物理 free 不能输出虚构 Headroom。未登记任务未来仍可增长，因此 Headroom 是瞬时估计，不是保证。

### 示例（忽略驱动额外占用，R=4 GiB）

GPU 0 容量 96 GiB：A 40G 配额实际用 36G，B 24G 配额实际用 8G，Native 使用 12G。已用 56G，物理 free 40G，登记配额 64G，未兑现 20G；Headroom = 40 - 20 - 4 = 16G。

Native 若从 12G 增长到 32G，物理 free 降至 20G，Headroom = -4G，报告 `OVERCOMMITTED`，但不终止任何进程。Native 可以竞争尚未真正分配的显存，造成 vGPU 在未达上限前 OOM；不能将“已登记”描述为已预留物理显存。

## 3. 算力语义

`force 30` 是软件限流目标，非 30% 的专用 SM 或吞吐保证；`disable` 可自由竞争。原生/不限流任务可能使用全部硬件，带宽、缓存、功耗和调度仍共享。固定 cap 总和 50% 不意味着还有 50% 保证可用，甚至多个 force 任务各自的实际吞吐与 cap 可能差异很大。

输出：真实 GPU Utilization、可获取的进程/资源域利用率（标明采样和来源）、注册的 Compute Caps、Uncapped Slice 数量和 Unmanaged 进程数量。绝不输出 `Available Compute: 100%-caps` 作为保证。cap 总和 >100% 时提示逻辑上限超额，而非判断实际 GPU 已超负荷。独立 Core 不承诺 default 的自动竞争检测；Elastic 不进入首版。

## 4. 准入与警告

| 情况 | 默认行为 |
|---|---|
| 配额在物理容量和可信估计预算内 | 登记并启动 |
| 已知 Headroom 不足 | 拒绝；显式 `--allow-overcommit` 可放行并标记风险 |
| 多个 CLI/容器同时申请 | Node Agent 事务内核对并登记；Pending 计入；所有设备同时成功或失败 |
| Native 后续增长 | 刷新、告警，不修改运行进程 |
| 算力 cap 总和 >100% | 提示，不强制拒绝 |
| Node Agent 不可用或物理状态无法可靠取得 | 节点模式下新申请失败；不静默退化到 Local |
| Local Mode 仅局部可见 | 明确显示局部估计，不宣称节点全局一致 |
| 活动状态不明 | Unknown，保留配额；禁止自动删除可能仍被使用的 Cache |
| 缓存配额与登记不一致 | 报告实际和 requested 两个值；保守计算并提示检查 |

HaMIG 只约束经过它登记的申请，无法与直接 CUDA 分配做全局原子事务。Native 可以在检查后立即增长，准入成功不是硬件预留。默认禁止单卡申请大于物理容量；overcommit 不表示允许错误配置、缺失设备或无法校验的节点状态。

## 5. CLI / TUI 设计

默认 `hmig` / `hmig status` 紧凑显示所有可见物理卡，同时展示物理用量和逻辑配额。示例数值与上文一致（安全余量 4G）：

```text
HaMIG  |  node: gpu-server  |  scope: node  |  fresh
GPU 0  RTX PRO 6000   96 GiB                    GPU-Util 72%
  Physical used / free : 56 / 40 GiB
  Registered quota     : 64 GiB
  Unconsumed quota     : 20 GiB
  Native / Unmanaged   : 12 GiB / 1 process
  Allocation headroom  : 16 GiB (estimate, reserve 4 GiB)
  Compute caps         : 30% registered | 1 uncapped slice

  SLICE       USED      LIMIT     COMPUTE    PROCS    ORIGIN
  model-a     36 GiB    40 GiB    30% cap    2        compose
  model-b      8 GiB    24 GiB    shared     1        cli

  UNMANAGED   PID       VRAM      COMMAND
              20132     12 GiB    python
```

- `hmig status -d 0`：单卡详细列表，`--json` 输出稳定结构；`hmig ls` 按 Slice 展示多卡配额；`hmig ps` 按 GPU/进程筛选；`hmig inspect` 展开成员、Cache ABI、启动来源、状态原因。
- `hmig top`：默认 1s 刷新（可配置），设备总览/资源域/进程/诊断视图，支持筛选、展开详情、排序；实时图仅保存进程内短窗口，不做实验历史数据库。适配窄终端和无彩色环境；只读，无 kill 操作。
- 视觉编码：物理用量与逻辑预算分开；cap 用数字而非误导性的独占比例条；未知用 `—` 或 `unknown`，超额显示警告。
- 每个 JSON Snapshot 带 schemaVersion、scope、timestamp、quality、warnings；数值统一 bytes 和百分比或 ratio（字段名明确），nullable，不用 0 替代未知。设备 UUID 和 Slice ID 稳定关联。

## 6. 后续 Exporter

Prometheus 可选：默认监听本机，显式配置远程访问。指标 `hamig_gpu_memory_{total,used,free,allocated}_bytes`、`hamig_gpu_memory_headroom_bytes`、`hamig_gpu_utilization_ratio`、`hamig_gpu_registered_compute_caps_ratio`（可能 >1）、`hamig_slice_memory_{limit,used}_bytes`、`hamig_slice_compute_limit_ratio`（仅有限 cap）、`hamig_snapshot_quality`。以 UUID/Slice ID 为主要标签，控制高基数和敏感进程信息，不伪造缺失指标。可与 vLLM 独立服务监控配合，但 HaMIG 不承担模型指标采集。
