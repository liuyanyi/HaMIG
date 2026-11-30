# HaMIG

**Lightweight GPU slicing and observability powered by HAMi-core.**

> 设计基线 v0.1 · 2026-11-26 · 尚未实现或实机验收

HaMIG 是面向 Linux 和 Docker 的独立 NVIDIA GPU 软件切分与资源观测工具。用户可在长期运行的开发容器中按需启动受限 CUDA 程序，也可直接通过 Docker Compose 声明服务的显存、算力上限。原生 GPU 程序仍可照常运行。

HaMIG = HAMi + MIG。名称借用 MIG 的分片概念，但 HaMIG 不创建 NVIDIA MIG 实例、不要求 MIG 模式，也不是 Project-HAMi 官方组件。

## 目标体验（拟议接口，并非已发布命令）

```bash
hmig                          # GPU 总览
hmig top                      # 实时 TUI
hmig ps                       # GPU 进程列表
hmig ls                       # 软件资源域列表
hmig run -d 0 -m 40g -- vllm serve /models/model-a
hmig run -d 0 -m 24g -c 30 -- python train.py
hmig shell -d 0,1 -m 48g      # 每张卡 48 GiB，共用一个 Slice
```

部署侧：宿主机一次性注册 Docker Runtime 后，服务只需如下声明，直接执行原生 `docker compose up -d`。

```yaml
services:
  model:
    image: ${VLLM_IMAGE}
    runtime: hamig
    environment:
      HAMIG_SLICE: "0:40g"
      HAMIG_COMPUTE: "30"
    command: ["--model", "/models/model-a"]
```

## 设计文档索引

| 文档 | 用途 |
|---|---|
| [01 产品范围与命名](01-product.md) | 已确定目标、原则、功能边界 |
| [02 架构与资源域](02-architecture.md) | Local/Node 模式、Registry、生命周期、数据模型 |
| [03 CLI 与运行时管理](03-cli-runtime.md) | 命令、参数、HAMi 注入、安装升级 |
| [04 Docker 与 Compose](04-docker-compose.md) | OCI Runtime Wrapper、接入契约与故障处理 |
| [05 资源观测与配额](05-observability.md) | NVML、HAMi Cache、Native、计算公式、TUI |
| [06 实施计划与验收](06-roadmap-testing.md) | 阶段、验收、风险与验证顺序 |
| [07 上游参考与决策记录](07-references-decisions.md) | 原始资料、已定与待验证事项 |
| [Compose 示例](examples/compose.yaml) | 直接使用 runtime 的目标配置样例 |

## 边界

HAMi-core 提供的是应用层显存上限与软件算力限流，不是物理显存预留、算力保底或强租户隔离。Native 进程不受 HAMi 控制，仍可能竞争未分配的显存、算力和带宽。HaMIG 只登记、观测、检查自身管理的 Slice；不调度实验、不排队、不杀死其他用户进程、不接管容器生命周期。

本文档集是开发输入，不是安装包。所有 CLI、环境变量（`HAMIG_*`）、Agent API、OCI Wrapper 均为 HaMIG 设计契约；是否可投入生产取决于实机验收。上游 HAMi-core 版本必须通过兼容性测试后锁定。
