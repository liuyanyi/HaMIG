# 06 · 实施计划与验收

## 1. 技术验证门槛（先做，不开发大而全平台）

必须先针对原版 HAMi-core 做最小实机 PoC，锁定一个 commit / artifact / Cache ABI，不以 main 分支最新即兼容为前提。建议首先在空闲 NVIDIA GPU 上测试，避免影响共享服务；再覆盖 RTX PRO 6000 Blackwell、RTX 3090/3060 Ti（若可用）。

| 编号 | 验证 | 成功标准 |
|---|---|---|
| T01 | PyTorch 查询/分配 | 40G Slice 感知配额；使用普通 CUDA 分配测量达到上限后拒绝，记录物理显存与开销 |
| T02 | 同容器同卡两 Slice | 独立 Cache；40G/24G 配额分别生效；父容器原生程序不被注入 |
| T03 | 同 Slice 多进程 | spawn/fork/exec 与框架多 worker；聚合配额只计一次且不能独立用满各自配额 |
| T04 | CUDA 设备映射 | 非连续索引、顺序重排、UUID、容器内外映射；逐卡不等配额落在正确物理卡 |
| T05 | Native 混用 | Native 仍看到原生设备；真实占用变化可观测；未兑现配额风险准确提示 |
| T06 | 算力控制 | Shared/force 30/50、同卡组合、单/多进程；测量实际利用率、吞吐/延迟；不要求严格等比分配 |
| T07 | Cache ABI | 解析正确、截断/坏 magic/未知 ABI 安全拒绝、活跃写入时不崩溃；与 CUDA/NVML 对照 |
| T08 | 锁和进程统计 | `/tmp/vgpulock` 要求、跨容器路径、UID、并发、PID namespace；锁定版行为可靠 |
| T09 | vLLM 多实例 | 参考上游 eager 模式再验证 CUDA Graph、高性能 attention/allocator；按 Slice 容量确认预算 |
| T10 | 多卡推理训练 | NCCL、TP/DP/EP、torchrun；校验每卡内存、吞吐、通信、退出清理 |
| T11 | Blackwell 专项 | CUDA 13.x、NVFP4、FlashInfer、Local Inference Lab vLLM 镜像等真实路径；记录兼容性与限制 |
| T12 | Docker Wrapper PoC | 原生 docker/compose up，GPU 正确注入、容器日志/entrypoint/退出状态不变 |
| T13 | 文件配额交付 | docker exec、环境清洗、SSH/sudo（支持范围内）均与主进程共享配额和 cache，不误建默认缓存 |
| T14 | Docker 生命周期 | create/start 失败、restart、force-recreate、stop、rm、Agent 重启；无活进程误清理、无重复登记 |

上游 Workshop 的 vLLM 示例使用 eager 模式，不能作为 CUDA Graph/NVFP4 已兼容的证据。目标 `--gpu-memory-utilization 0.9` 通常应针对受测虚拟容量核对，若框架版本使用其他 NVML 路径或 allocator 则不能假设一致。

## 2. 阶段规划

### M0 · Compatibility PoC

直接运行 HAMi-core 示例，输出 `compatibility-matrix.md`，记录驱动/CUDA/镜像、Core commit、Cache ABI、分配限制、SM 限流、设备顺序和已知不支持场景。完成 T01–T08 基础验证，再进入产品实现；并行验证 T12–T14 的关键路径，若 Wrapper 不可行先查清原因，不以 Compose override 替换已定交互。

### M1 · Local v0.1

- Go 工程、命名、CLI 骨架和运行时安装/doctor。
- SliceSpec、参数校验、唯一 Cache、Run/Shell、多卡、Shared/Capped、信号转发。
- 本地 Registry（锁/原子持久化），Active/Pending/Unknown/Released 对账。
- Raw NVML + HAMi Cache parser，`hmig` / `devices` / `ls` / `ps` / `inspect`、JSON、基础 top、gc。
- Native/Unmanaged 识别、配额估算和局部 scope 标记。

验收：已有 Docker 内不改宿主驱动即可运行两个独立 Slice；原生 CUDA 不被全局 hook；超额登记警告或拒绝；异常退出无活 Cache 被删除；状态显示真实/逻辑两个视图。Local 不承诺跨容器全局预算。

### M2 · Node & Docker v0.2（团队首个完整可用版本）

- `hamigd`、Unix Socket、权限校验、持久 Registry、多卡原子准入、恢复对账。
- 宿主机权威 NVML、容器 PID/cgroup 映射、跨 Docker 资源域观测。
- `hamig-runtime`，一次性 `setup docker`，原生 Compose 配置；容器级注入、重启、失败回滚。
- TUI 完整详情、过滤、scope/quality/风险展示；现有开发环境接入手册。

验收：两个开发 Docker + 至少两个 Compose 服务共享同一节点资源视图；并发申请不会产生重复/部分登记；原生 `docker compose up -d` 无 override；变更服务配额后原生 recreate，其他服务无需停止；Agent 宕机不杀死已有程序；不干预 Native，能提示冲突。T12–T14 必须通过。维护管理员可回滚安装文档。

### M3 · v0.3+ 稳定性增强

扩展硬件/镜像/驱动矩阵、Prometheus Exporter、外部 HAMi Cache（显式授权）发现、可选 Elastic 研究、发行包和长期维护。Elastic 只有在跨资源域竞争检测（含 Native）、Core 限流开关有效性、延迟和故障恢复实测后才发布；不是当前核心依赖。持续不引入实验调度、Web UI 或任务管理平台。

## 3. 自动化测试矩阵

| 层级 | 测试重点 |
|---|---|
| Unit | 单位与规格解析，UUID/索引映射，cap 归一化，预算边界、负值、未知字段，状态机，幂等和权限 |
| Cache fixture | 支持 ABI 的真实脱敏样本、损坏/截断文件、未知版本、并发更新、边界 fuzz |
| Registry integration | 多进程并发，原子登记，多卡失败回滚，持久化崩溃恢复，重复 release |
| Process integration | 信号/退出码、后台子进程、exec、PID 重用、无 CUDA 初始化的 Shell |
| Docker integration | OCI 参数透传、错误配置、daemon 配置合并/回滚、镜像 Entrypoint、设备映射、重启/recreate |
| Real GPU | T01–T14，软隔离和原生混用，记录 p50/p95/p99 延迟、吞吐、GPU 利用率和显存；不使用模拟测试替代 |

性能评估对照 Native vs Shared vs Capped，并分别运行单模型、同卡多模型和训练/推理混合；固定模型、输入长度、并发、采样、CUDA/driver/框架版本。只报告实测开销，不能承诺固定 1% 或 50% 吞吐。

## 4. 版本发布和风险

| 风险 | 控制措施 |
|---|---|
| HAMi 未覆盖特定 CUDA allocator/API | 锁定 Core；针对实际 PyTorch/vLLM 路径验证；公开不支持矩阵 |
| Native 消耗剩余物理显存/算力 | 展示真实用量与未兑现配额；告警；不承诺保留资源 |
| Cache ABI 变化/统计误差 | 版本化解析、fixture、保守估计、unknown，不盲目读取 |
| PID namespace 或 detached 进程误判 | 宿主机映射、cgroup/Cache 证据，Unknown 保留登记 |
| 容器级注入与 Docker exec 不一致 | 固定 Core 文件交付机制验证，不能仅依赖 OCI process.env |
| OCI Wrapper 与 NVIDIA Runtime 组合冲突 | 先 PoC，明确支持版本，失败拒绝，不劫持默认 Runtime |
| 宿主机特权和共享路径 | 最小权限、管理员路径白名单、Socket 权限、拒绝 symlink 逃逸 |
| 短命令冲突、名称归属 | 安装前检查、不覆盖，保留 hamig，文档明确非官方、发布前命名复核 |

发布使用 GitHub Actions + GoReleaser；单元和普通集成测试可在普通 CI 跑，真实 GPU 验收使用独立有 GPU 的 runner/手工受控流程。发布版本携带兼容矩阵、上游 commit、构建哈希、许可证和 NOTICE、升级/卸载/回滚说明。默认仅使用验证过的 runtime build，不宣称全部 CUDA 版本兼容。

[M0 单卡测试包与运行方法](../m0/README.md)
