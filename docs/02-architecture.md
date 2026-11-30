# 02 · 架构与资源域

## 1. 总体架构

```mermaid
flowchart TD
    CLI[hamig / hmig CLI & TUI] --> CORE[Slice Spec / Runtime Manager / Registry]
    OCI[hamig-runtime] --> CORE
    CORE --> LOCAL[Local Registry]
    CORE --> AGENT[hamigd Node Agent]
    LOCAL --> OBS[Observer]
    AGENT --> OBS
    OBS --> NVML[Raw NVML + procfs]
    OBS --> CACHE[HAMi Cache Reader]
    CORE --> INJ[Environment / OCI Injector]
    INJ --> HAMI[Upstream libvgpu.so]
    HAMI --> GPU[NVIDIA GPU]
    NVML --> GPU
    HAMI --> CACHE
```

CLI 与 OCI Wrapper 共用 SliceSpec、验证、运行时选择和注入生成逻辑。Registry 管理资源域，Observer 输出统一 Snapshot。HAMi-core 不改源码；缓存解析参考 KAI-resource-isolator，不引入 Kubernetes Informer 或调度依赖。

## 2. Local 与 Node 两种运行方式

**Local Mode**：裸机或一个现有容器内无需后台服务即可启动。使用用户/实例私有 Registry（JSON + `flock`），观测该环境可见的 GPU、已知 Cache、可访问进程。必须显式标记 `scope=local`，无法推断未接入容器的配额。所有准入判断都是局部估算。

**Node Mode**：共享服务器推荐部署 `hamigd`，统一登记、原子准入、读取宿主机原始 NVML、解析 Cache、映射 PID、发现失效状态。Agent 使用 Unix Socket，不暴露公网端口，无 Redis、外部数据库或 Kubernetes。选择嵌入式 SQLite（建议）或可靠的原子文件存储，首版实现以可恢复性优先。Agent 不启动/调度实验，不控制 CUDA 运行。

节点模式下客户端必须向 Agent 登记成功才能启动新受管资源域。若 Agent 不可达，已有程序继续运行，查询显示不可用或缓存过期；新申请失败，不能自动降级为 Local 并绕过节点检查。用户可以明确选择独立 Local 模式，但必须了解其资源可见性限制。

现有容器如果没有预挂载 Socket/Cache 根目录，可以立即本地使用 CLI；跨容器可见性需要在容器创建时挂载、使用管理员配置的接入方式，或有授权的宿主机发现机制。普通运行中容器不能靠一个 CLI 安装就自动增加 bind mount。

## 3. 资源模型

| 实体 | 稳定身份 | 内容 |
|---|---|---|
| Device | GPU UUID | 设备索引/名称、PCI 地址、物理容量、驱动状态 |
| Slice | 随机全局唯一 ID | 一组 GPU 及其逐卡逻辑配额，对应独立 HAMi 统计域 |
| Process | host PID + starttime + boot ID（可用时） | 物理 GPU 使用量、用户、容器、关联 Slice |
| Snapshot | 时间戳 + 观测范围 + generation | 各 Device/Slice/Process 指标、缺失字段、警告 |

Slice 不是实际 GPU 设备，不产生新的 GPU UUID；一个多卡 Slice 也不是每卡各一个独立 Job。以物理 GPU UUID 作 Registry 主键。索引只是输入便利形式：CLI 在其可见环境内解释索引；Compose 在宿主机解释索引。不得直接假设 NVML 枚举顺序等于 CUDA ordinal。创建前解析并验证 CUDA 实际设备映射，逐卡限制必须与所选 HAMi ABI 的索引语义匹配。

SliceSpec（内部 JSON 概念示例，schemaVersion=1）：

```json
{
  "schemaVersion": 1,
  "id": "slc-7b2b8d7e",
  "name": "model-a",
  "origin": "cli",
  "devices": [
    {"gpuUuid": "GPU-example", "memoryLimitBytes": 42949672960, "computeCapPercent": 30}
  ],
  "computePolicy": "force",
  "runtime": {"backend": "hami", "buildId": "verified-build-id", "cacheABI": "verified-abi"},
  "owner": {"uid": 1000, "containerId": null},
  "cachePath": "slices/slc-7b2b8d7e/usage.cache",
  "state": "pending",
  "generation": 1,
  "createdAt": "2026-11-26T08:00:00Z"
}
```

`computeCapPercent=null` 表示不限；不存在的指标也用 `null`，不用 0 伪造。实际资源统计与用户申请值分别记录。运行时 buildId 包含上游 commit、构建目标和 artifact hash。完整 ID 必须足够随机；示例仅为占位。

## 4. 状态机和资源生命周期

```mermaid
stateDiagram-v2
    [*] --> Pending: 原子登记
    Pending --> Active: 启动成功，或有活动租约/进程
    Pending --> Released: 确认启动失败且无子进程
    Pending --> Unknown: 无法确认是否启动
    Active --> Unknown: 观测失效或进程归属不明
    Unknown --> Active: 恢复证据
    Active --> Released: 确认作用域与成员全部终止
    Unknown --> Released: 有可靠终止证据
    Released --> [*]: GC 清除无引用缓存
```

- Pending 即计入显存登记预算，解决并发申请窗口；尚未有 CUDA Context 也可能是合法资源域（例如空闲 Shell）。
- Active 以资源域实际存活为依据，不以瞬时 GPU utilization 判断。空闲不意味着释放。
- CLI 正常退出、Ctrl-C、SIGTERM 时传递信号，保留应用退出码，检查仍存活的子进程；不能简单按启动器 PID 退出释放。
- 后台化、double-fork、exec、容器 PID 命名空间会让进程树追踪变复杂。用可信进程身份、可读 Cache 成员、容器 cgroup/生命周期作为互补证据。能观测到进程映射才确认释放；否则 Unknown 继续计入预算。仅在启动器存活证据足以确认时使用租约，不按心跳超时直接释放活进程。
- 容器级 Slice 使用容器 ID + start generation 区分重启。每次新建/重启使用新 Cache 路径；从未成功创建的对象要回滚。绝不删除仍被映射的 Cache 或正在使用的动态库。
- 不开放在线 resize/release 活 Slice；`gc` 只清理已确认无引用的状态和缓存。管理者可以查看 Unknown 原因并修复观测，而不是盲目强制释放。

## 5. 存储和通信

```text
/etc/hamig/config.toml
/var/lib/hamig/
  runtimes/hami/<build-id>/libvgpu.so
  registry.db
  slices/<id>/spec.json
  slices/<id>/usage.cache
  slices/<id>/limits.env       # 仅容器级且经验证时使用
  locks/
/run/hamig/agent.sock
```

Registry 是逻辑配额的权威来源，Cache 是实际生效配置和进程统计的证据，NVML 是物理使用量的来源。三者不一致必须报告，不静默覆盖。

Node API 拟议 v1：`POST /v1/slices`（幂等登记+准入）、`POST /v1/slices/{id}/attach`（绑定已启动作用域）、`POST /v1/slices/{id}/release`（请求核实释放）、`GET /v1/snapshot`、`GET /v1/slices/{id}`、`GET /v1/health`。所有写操作校验所有者和幂等键，释放须核实。节点 Agent 对同卡乃至多卡申请执行原子事务，按 UUID 稳定顺序加锁或单事务处理，禁止部分成功。状态快照带采集时间与完整性。Agent 恢复时重新对账，不清空全部状态。

安全：Socket 按组授权，Linux peer credentials 可作为宿主机身份信号但不等于容器内用户身份；校验 user namespace/cgroup 映射。Cache 路径由工具生成，禁止用户指定任意宿主路径；隔离目录权限，拒绝符号链接逃逸，限制文件大小、解析范围和访问权限。可写共享缓存不是可信安全边界。避免暴露进程环境、令牌和完整敏感命令行。详见 Docker 设计。

## 6. 技术栈与代码结构（建议）

Go；Cobra；Bubble Tea + Lip Gloss；NVIDIA go-nvml；KAI-resource-isolator Cache ABI 参考；OCI runtime-spec；SQLite 或原子 JSON；HTTP over Unix Socket；GoReleaser / GitHub Actions。版本和依赖待初始化仓库时锁定。无需自研 CUDA Hook。

```text
cmd/hamig/
cmd/hamig-runtime/
cmd/hamigd/
internal/cli/
internal/runtime/hami/
internal/slice/
internal/registry/
internal/launcher/
internal/observer/{nvml,hamicache,procfs}/
internal/integration/oci/
internal/agent/
internal/tui/
internal/exporter/
api/
examples/
tests/{unit,integration,gpu}/
docs/
```
