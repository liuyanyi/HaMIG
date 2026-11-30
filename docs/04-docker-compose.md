# 04 · Docker 与 Compose 原生接入

## 1. 用户体验：不增加部署命令

宿主机管理员一次性安装 NVIDIA Container Toolkit 和 HaMIG，注册名为 `hamig` 的 OCI Runtime。之后用户仍使用普通 Docker / Compose，不要求生成 override 文件，不使用 HaMIG Compose wrapper，不要求修改镜像或 Entrypoint。

```yaml
services:
  model-a:
    image: ${VLLM_IMAGE}
    runtime: hamig
    environment:
      HAMIG_SLICE: "0:40g"
    ports: ["8001:8000"]
    command: ["--model", "/models/model-a", "--gpu-memory-utilization", "0.9"]
  model-b:
    image: ${VLLM_IMAGE}
    runtime: hamig
    environment:
      HAMIG_SLICE: "0:24g"
      HAMIG_COMPUTE: "30"
    ports: ["8002:8000"]
    command: ["--model", "/models/model-b", "--gpu-memory-utilization", "0.9"]
```

```bash
docker compose up -d
docker compose stop model-b
docker compose up -d --force-recreate model-a
```

这是目标配置，尚不能直接运行，须先实现并实测 Wrapper。`runtime` 是 Docker 原生字段，`HAMIG_*` 为 HaMIG 自定义契约。vLLM 镜像及 command 应与具体镜像 Entrypoint 匹配。

普通 Docker 对应：

```bash
docker run --rm --runtime hamig \
  -e HAMIG_SLICE=0:40g -e HAMIG_COMPUTE=30 \
  my-image python train.py
```

保持 Native：`docker run --gpus all ...`，或继续使用原有 Compose GPU reservations，不添加 `runtime: hamig`。HaMIG 不成为 Docker 默认 Runtime。

## 2. 服务级配置契约

| 字段 | 示例 | 规则 |
|---|---|---|
| `HAMIG_SLICE` | `0:40g,1:64g` | 必填；宿主机索引或 GPU UUID，每卡显存规格 |
| `HAMIG_COMPUTE` | `50,80` | 可选；单值广播、逐卡列表、100 表示不限 |
| `HAMIG_NAME` | `qwen` | 可选资源域显示名 |
| `HAMIG_ALLOW_OVERCOMMIT` | `true` | 可选，默认 false；是否允许已知显存预算超额 |
| `HAMIG_RUNTIME_VERSION` | 经过验证的 build ID | 可选，受宿主机允许列表约束 |

示例：`HAMIG_SLICE: "GPU-<full-uuid>:40g"`。选择器中冒号区分设备与内存，逗号区分设备。校验与 CLI 共用。无 `HAMIG_SLICE` 时，首版 Wrapper 明确拒绝缺失配置，避免误以为容器受限；普通容器使用现有 Runtime。为新建开发容器提供自动挂载工具的模式可后续单独定义，不与服务级 Slice 混用。

`HAMIG_SLICE` 是设备选择与配额的唯一事实源。Wrapper 将它解析为物理 UUID 后，使用 NVIDIA Container Runtime 支持的设备选择机制，建立真实可访问的设备集合。与用户显式 `--gpus`、Compose device reservations、CDI 设备请求、`NVIDIA_VISIBLE_DEVICES`、`CUDA_VISIBLE_DEVICES` 发生矛盾时拒绝启动，并提示只保留一致的选择；区分镜像默认 `NVIDIA_VISIBLE_DEVICES=all` 与实际额外设备注入，不能假设通过改写环境即可撤销所有已注入设备。首版文档推荐不同时使用额外 `gpus`/device reservations。NVIDIA driver capabilities 至少满足 CUDA 和必要观测，不无条件增加权限。

## 3. OCI Wrapper 架构

```mermaid
flowchart TD
    A[Docker Compose / Docker CLI] --> B[Docker Engine / containerd]
    B --> C[hamig-runtime]
    C --> D[解析 OCI spec / HAMIG_SLICE]
    D --> E[hamigd 原子登记与预算检查]
    E --> F[注入 libvgpu / Cache / limits / device selection]
    F --> G[nvidia-container-runtime]
    G --> H[配置的底层 OCI Runtime]
    H --> I[原始镜像进程]
```

这是拟采用的 runc drop-in wrapper 方案，而非替换 Docker、containerd 或 NVIDIA Runtime。Docker 官方支持注册此类替代运行时；NVIDIA Runtime 支持 OCI 环境变量选择设备。但 Wrapper 与 containerd shim 的协议兼容及 NVIDIA 的 legacy/CDI/auto 模式组合仍需 PoC 验证，不能将官方支持的扩展机制等同于 HaMIG 已实现。

实现要求：

- 正确解析 OCI Runtime 的全局选项、bundle 路径、容器 ID 和子命令；非创建命令按协议透传。不得将底层 Runtime 写成同名 `hamig-runtime` 造成递归。使用管理员指定的绝对下游路径，不经 shell 执行。
- 在可修改 OCI Spec 的创建阶段完成登记、注入与配置，尽量原子写入并记录 generation。不要在 `start` 后试图修改已建立的 mount/device namespace。
- 注入受锁定版本的只读动态库、独立 per-Slice 可写 Cache 目录、Core 所需锁目录、配额配置。不得把整个节点状态库、Docker Socket 或管理员目录以读写方式暴露给业务容器。
- 检查 NVIDIA Runtime 最终实际注入的设备、CUDA ordinal、HAMi Cache 身份；无法保证映射时拒绝受限启动。维护正式支持的 Docker/containerd/Toolkit 模式矩阵。
- 保持原镜像 Entrypoint、Cmd、工作目录、用户、信号、资源限制及标准日志语义，不强制使用新的 entrypoint。相同 OCI 规范不得重复注入。
- Node Mode 是服务级 Wrapper 的默认依赖：Agent 原子登记后才能创建，失败不回退到不受管的 Native 启动。已有容器继续运行不依赖 Agent 存活。

## 4. 容器级注入与 `docker exec`

进程级 `hmig run` 使用 `LD_PRELOAD` 和环境变量；但 Compose 的服务级目标是容器内 CUDA 进程共享同一 Slice。仅修改 OCI 创建时 process.env 并不保证后续 `docker exec`、SSH、sudo 等进程都继承该配置。

建议锁定支持 file-backed limit delivery 的 HAMi-core 版本，参考上游 `/overrideEnv` 机制。对明确声明 `runtime: hamig` 的容器：

1. 生成只读的容器级配额文件，包含限额及唯一 cache identity。
2. 通过已验证的 `/overrideEnv` 文件读取机制提供配置；确保在共享区域初始化前读取，先验证环境缺失的路径。
3. 对容器内 `/etc/ld.so.preload` 采用受控的只读注入或兼容机制，确保动态加载路径存在；保留已有合法 preload 内容或明确拒绝冲突，不覆盖宿主机的文件，不修改镜像原始层。
4. 检查 UID/GID、rootfs 只读、动态加载器兼容性、路径冲突、env 清洗场景。若不能保证同一 Cache 与限额，拒绝声明为完整服务级支持。

上游相关修复：HAMi Issue #2125、HAMi-core PR #357，以及 device plugin file delivery 机制。以锁定 commit 的实测结果为准，不把任意版本的 `/overrideEnv` 当作可靠接口。

容器级全局 preload 可能影响非 CUDA 进程、静态程序及特殊动态链接环境；首版以受测 glibc CUDA 镜像为支持范围。用户具有足够权限仍可能绕过软件限制，不能将此做成不可信多租户强隔离承诺。

## 5. 容器状态对账与清理

| 事件 | 行为 |
|---|---|
| 创建开始 | 原子登记 Pending，计入配额 |
| 下游 create 失败 | 确认无残存作用域后回滚 |
| start 成功 | 绑定真实容器/cgroup/进程身份，进入 Active |
| start 失败 | 核实无成员后释放；证据不足为 Unknown |
| stop / kill / 容器崩溃 | 不自动按事件名释放，核实 cgroup、成员和 Cache |
| restart / recreate | 识别新 generation，使用新 Cache，避免复用旧配额；不要重复登记同一启动实例 |
| delete 或 Agent 恢复 | 根据容器、进程与 Cache 的证据进行 reconcile |
| 已有服务运行时 Agent 崩溃 | 服务继续运行；新登记暂停，恢复后对账 |

Docker 事件（若授权访问）可以作为线索而非唯一事实源；Agent 需要周期性 reconcile 和可审计错误。生命周期协议在 Docker/containerd 实机验证后确定，不假设所有重启都会以相同命令序列经过 Wrapper。必须防止 restart 复用旧 spec/cache 或遗留 Pending 造成假配额。

## 6. 宿主机一次性安装

```bash
sudo hmig setup node
sudo hmig setup docker
```

`setup docker` 预览/验证/备份 Docker daemon 配置，按授权将下列配置合并入已有 JSON：

```json
{
  "runtimes": {
    "hamig": {"path": "/usr/local/bin/hamig-runtime"}
  }
}
```

保留 `default-runtime`、NVIDIA runtime 及其他设置；不得覆盖全部 daemon.json。验证二进制、NVIDIA Toolkit、Agent、权限和 Docker 配置后，提示需要 reload 的操作和可能影响，由管理员确认执行。优先使用当前版本支持的 reload，不默认重启共享服务器 Docker；若必须重启需维护窗口。卸载前确认没有运行中的容器仍引用该 Runtime，保留可回滚配置。

首版支持 Linux rootful Docker；rootless Docker、Podman、不同 OCI shim、非 glibc 镜像和复杂 CDI 组合列为待验证。Wrapper 是宿主机特权代码：禁止任意用户指定宿主挂载路径/程序路径，不信任镜像环境变量作为授权凭证。

## 7. 已有开发容器接入与备用路径

已有 `--gpus all` 容器内可独立安装 HaMIG，按进程 `hmig run/shell`，不影响原生程序。若需节点全局资源视图，应在开发容器创建时配置必要的 Socket 与受限 Cache/Runtime 挂载；也可使用由管理员提供、经过授权的宿主机接入机制。只安装 CLI 不会凭空获得宿主机文件访问权。

OCI Wrapper 未验收期间允许用普通 Compose bind mount + HAMi 官方环境变量做技术实验；这个备用路径仅是验证手段，不是最终标准使用体验，也不得自动生成 override。动态库与 Cache 挂载须按容器隔离并与实际 UID 权限匹配。最终用户应只需要 `runtime: hamig` + `HAMIG_SLICE`（可选算力）以及原生 `docker compose up -d`。
