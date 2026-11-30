# 07 · 参考资料与决策记录

## 1. 决策基线（2026-11-26）

| ID | 决策 | 状态 |
|---|---|---|
| D01 | 品牌 HaMIG，正式命令 hamig，短命令 hmig；不用 gpu | 用户确认 |
| D02 | 原版 HAMi-core 作为底层，不自研 Hook，不启用硬件 MIG | 已定方向 |
| D03 | Native 继续自由运行；管理 Slice，不管理实验 Job | 已定方向 |
| D04 | 开发 Docker 内进程级 run/shell，部署侧服务级 Slice | 已定方向 |
| D05 | Docker Compose 原生 runtime: hamig + HAMIG_SLICE/COMPUTE，直接 up；不生成 override | 已定交互，底层待 PoC |
| D06 | 物理使用量与逻辑配额并列展示，未登记进程单独观测 | 已定方向 |
| D07 | Shared / Capped 稳定支持，Elastic 暂缓 | 设计基线 |
| D08 | Local 无 Daemon；共享节点使用可选 hamigd，服务级 Wrapper 默认依赖节点登记 | 实现建议 |
| D09 | Go / Cobra / Bubble Tea / NVML / Cache parser | 实现建议 |
| D10 | 1 GiB 默认可配置安全余量、原子登记、Unknown 保守占用、拒绝已知超额且可显式覆盖 | 实现建议，待实测 |
| D11 | 首版 rootful Linux Docker、受测 glibc CUDA 镜像；不宣称强隔离 | 支持范围建议 |

此次文档将此前分散提案收敛为完整设计。D08–D11 的细节是为避免实现歧义而新增的工程默认值，不代表已在服务器验证或用户逐项批准。用户可在仓库初始化时调整。项目许可证尚未决定；引用或复用上游代码必须遵守各自许可证和 NOTICE。正式发布前检查 `hamig` / `hmig` 注册表、PATH、品牌命名与商标，已有短命令绝不覆盖。

## 2. 上游事实依据（公开资料，2026-11-26 核对）

| 资料 | 用途 |
|---|---|
| [HAMi-core](https://github.com/Project-HAMi/HAMi-core) / [中文 README](https://github.com/Project-HAMi/HAMi-core/blob/main/README_CN.md) | 官方构建方法、显存/SM 上限、逐卡配置、共享 cache、独立运行锁目录 |
| [HAMi Workshop Chapter 6](https://workshop.project-hami.io/course/06-real-models/) | 同一 GPU 两个 vLLM 实例、独立 Cache、按虚拟显存预算；示例使用 eager |
| [HAMi Helm 配置](https://github.com/Project-HAMi/HAMi/tree/master/charts/hami) | `force`/`disable`/默认竞争检测语义，file-backed limit delivery |
| [HAMi Issue #2125](https://github.com/Project-HAMi/HAMi/issues/2125) / [HAMi-core PR #357](https://github.com/Project-HAMi/HAMi-core/pull/357) | 环境清洗造成配额失效、文件配置初始化顺序修复；用于 exec/SSH 验收 |
| [KAI-resource-isolator](https://github.com/Project-HAMi/KAI-resource-isolator) | 独立 HAMi 集成及共享缓存监控设计 |
| [KAI Cache Reader Go package](https://pkg.go.dev/github.com/Project-HAMi/kai-resource-isolator/pkg/monitor/nvidia) | Cache ABI 解析、UsageInfo 接口参考 |
| [Docker alternative runtimes](https://docs.docker.com/engine/daemon/alternative-runtimes/) | Docker 支持 runc drop-in runtime 注册和配置 reload |
| [Docker Compose services](https://docs.docker.com/reference/compose-file/services/#runtime) | Compose 原生 runtime 字段 |
| [NVIDIA Container Toolkit Docker specialized configuration](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/docker-specialized.html) | NVIDIA_VISIBLE_DEVICES 索引与 UUID，设备选择 |
| [NVIDIA Container Toolkit architecture](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/arch-overview.html) / [CDI support](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/cdi-support.html) | 下游 Runtime 架构及不同设备注入模式 |
| [NVML Device Queries](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) / [go-nvml](https://github.com/NVIDIA/go-nvml) | 原始物理数据、GPU 进程、利用率、Go binding |
| [OCI runtime spec](https://github.com/opencontainers/runtime-spec) | OCI bundle / config / lifecycle 设计参考 |
| [canhazgpu](https://github.com/russellb/canhazgpu) | 共享服务器 CLI/未受管资源显示；不采用其预约调度/Redis 模型 |
| [SoftMig](https://github.com/karimali3/SoftMig) | 任务级 Cache、生命周期参考；不采用其 SLURM 流程或 Core Fork |

## 3. 当前未解决项（实现门槛，不应隐藏）

- 尚未锁定唯一 HAMi-core commit、发布二进制或 Cache ABI；需要实际硬件测试和许可证审查。当前引用上游文档不是版本兼容证明。
- OCI Wrapper 原生 Compose 的具体链路、NVIDIA 设备注入模式、restart/recreate、docker exec 的完整配额交付尚未 PoC；不承诺已可运行。
- 进程级多 Slice、多进程共享、逐卡映射、Cache 统计准确性、跨容器 PID 映射、权限与故障清理需验证。无证据不得标记 Native 或释放配额。
- Blackwell/NVFP4/CUDA Graph/FlashInfer/特殊 vLLM 多卡路径需实测；不保证性能或所有框架兼容。
- HAMi 的算力 cap 非保底，Native 不受控制，逻辑登记非物理预留；这是产品边界，不是待修复的简单 bug。
- 未创建 GitHub 仓库、未部署 Agent、未修改任何服务器配置。本套文档为代码实现与验收输入。
