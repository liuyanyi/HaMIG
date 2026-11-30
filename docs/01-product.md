# 01 · 产品范围与命名

## 1. 产品定义

HaMIG 面向共享 NVIDIA GPU 的科研服务器、个人开发环境与多模型部署服务器。核心问题不是分配实验任务，而是让软件切分可用、可见、可管理。

三个核心动作：Slice（显存/算力限制）、Observe（统一资源视图）、Integrate（裸机、已有 Docker、原生 Compose）。Runtime 管理与 Registry 是这些能力的基础设施。

## 2. 命名规范（已确认）

| 对象 | 名称 |
|---|---|
| 品牌 | HaMIG |
| 仓库 / 正式 CLI | `hamig` |
| 短命令 | `hmig` |
| OCI Runtime 二进制 | `hamig-runtime` |
| Docker Runtime 注册名 | `hamig` |
| 节点服务 | `hamigd` |
| 环境变量前缀 | `HAMIG_` |
| 系统配置 | `/etc/hamig/` |
| 节点持久状态 | `/var/lib/hamig/` |
| 节点 Socket | `/run/hamig/agent.sock` |
| 用户状态 | `${XDG_STATE_HOME:-$HOME/.local/state}/hamig/` |
| 用户运行时 | `${XDG_DATA_HOME:-$HOME/.local/share}/hamig/` |

`hmig` 为真实命令入口或指向 `hamig` 的软链接，不依赖 shell alias。安装前检查 PATH 和目标文件；冲突时不覆盖，并提示继续使用 `hamig`。禁止占用 `gpu` 这一通用命令。品牌命名已定，公开软件生态初查未发现明显同领域冲突；尚未进行所有注册表/商标审计，发布前仍需检查。

英文描述：Lightweight GPU slicing and observability powered by HAMi-core.

明确非 NVIDIA MIG 或 Project-HAMi 官方项目；不使用容易让人误认为硬件级隔离的宣传。

## 3. 用户场景

| 场景 | 用户操作 | 工具职责 |
|---|---|---|
| 现有开发 Docker | `hmig run -d 0 -m 40g -- ...` | 注入到该程序树，容器其余进程不变 |
| 开发交互环境 | `hmig shell -d 0 -m 40g` | 为继承环境的 CUDA 程序共享配额 |
| 多卡训练/推理 | `hmig run -d 0,1 -m 48g -- ...` | 每卡逻辑预算，同一 Slice |
| 多小模型部署 | `runtime: hamig` + `HAMIG_SLICE` | 服务级注入，使用原生 Compose 生命周期 |
| 原生 CUDA | 直接启动程序 | 不干预，仅在可观测范围内展示 |
| 服务器巡检 | `hmig` / `hmig top` | 物理、逻辑、实际用量、冲突风险 |

## 4. 完整功能边界

| 功能 | 首个可用版 v0.1 | 共享服务器版 v0.2 | 后续 |
|---|---|---|---|
| Runtime 安装、锁版本、doctor | 必须 | 扩展兼容矩阵 | 更多构建目标 |
| Run / Shell / 多卡 | 必须 | 节点准入 | — |
| Shared / Capped 策略 | 必须 | 必须 | Elastic（验证后） |
| Slice 登记、发现、状态、GC | 必须 | 跨容器、异常恢复 | 外部 Cache 自动发现 |
| NVML、Cache、原生进程视图 | 必须 | 宿主机权威视图 | Prometheus |
| 默认 status、ls、ps、inspect、JSON | 必须 | 必须 | — |
| TUI top | 基础实时刷新 | 完整详情和过滤 | 可选历史 |
| 原生 Docker/Compose | 手工注入作为实验备用 | OCI Wrapper 正式验收 | CDI 扩展等 |
| Node Agent | 接口预留 | 必须支持（共享节点） | 可选指标接口 |

不实现：实验 Job、任务队列、抢占、优先级调度、重试、预约时段、模型管理、API Gateway、集群编排、用户计费、Web Dashboard、驱动级强隔离、强制限制/终止 Native 进程。也不实现运行中安全缩减配额或实时迁移。此处的进程观测、Slice 生命周期和配额冲突检查是资源管理，不属于实验任务管理。

## 5. 运行模式

- Native：未注入 HAMi。保持用户原有操作方式。不是独占或预约。
- Shared：显存上限 + `GPU_CORE_UTILIZATION_POLICY=disable`，算力自由竞争。
- Capped：显存上限 + `force` + 1–99% 的算力上限。100% 归一化为不限，0 不代表禁止计算，产品层拒绝 0。
- Elastic：暂不开放为稳定能力；仅在外部竞争检测和限流开关行为通过验证后考虑。

所有模式可在同一物理 GPU 上共存（不启用 MIG 的受支持场景），但共享物理资源会产生干扰。固定配额是上限而非保底，不能用“100% 减配额和”计算保证可用算力。
