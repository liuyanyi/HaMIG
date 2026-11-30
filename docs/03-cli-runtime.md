# 03 · CLI 与运行时管理

## 1. 命令契约

正式入口 `hamig`；短入口 `hmig` 完全等价。无参数时展示 status。下列均为待实现接口。

| 命令 | 行为 |
|---|---|
| `hmig` / `hmig status` | GPU 总览，含逻辑配额、实际显存、冲突提示 |
| `hmig devices` | 物理 GPU 列表、UUID 和当前可见映射 |
| `hmig ls` | 活跃/待启动/未知 Slice；`--all` 可含尚未 GC 的已释放项 |
| `hmig ps` | GPU 进程与所属资源域；`--managed`、`--unmanaged` |
| `hmig inspect <slice-id-or-name>` | 配额、设备、进程、运行时、状态和诊断 |
| `hmig top` | 实时只读 TUI |
| `hmig run [flags] -- <command> [args...]` | 启动进程级受限程序 |
| `hmig shell [flags]` | 启动继承相同配额环境的 Shell |
| `hmig setup` | 初始化本地使用环境及运行时 |
| `sudo hmig setup node` | 安装/配置节点 Agent（显式授权） |
| `sudo hmig setup docker` | 检查 Toolkit、注册 OCI Runtime（不改默认） |
| `hmig runtime install [--version ...]` | 安装经校验的运行时构建 |
| `hmig runtime list/use/update/remove` | 多版本管理；有活动引用的版本禁止删除 |
| `hmig doctor` | 驱动、NVML、动态库、目录、设备映射、ABI 和连接诊断 |
| `hmig gc [--dry-run]` | 清理确认失效的 Slice |
| `hmig agent serve/status` | 节点管理接口（服务入口也可为 hamigd） |
| `hmig version` / `hmig completion` | 版本及命令补全 |

查询命令支持 `--json`，`status/devices/ps/top` 支持 `-d/--device` 过滤。JSON schema version、单位、scope、timestamp、warnings 明确。机器输出与日志分离。CLI 错误写 stderr，子程序 stdout/stderr 原样转发。不做 experiment/job 命令，也不接管 Docker Compose 命令。

## 2. Run 与 Shell 参数

```bash
hmig run -d 0 -m 40g -- vllm serve /models/model-a
hmig run -d 0 -m 24g -c 30 -- python train.py
hmig run -d 0,1 -m 48g -- torchrun --nproc-per-node=2 train.py
hmig run -d 0,1 -m 40g,64g -c 50,80 -- python train.py
hmig shell -d 0 -m 40g --name development
```

| 参数 | 语义 |
|---|---|
| `-d, --device` | 必填，当前环境可访问的设备索引或完整 GPU UUID，逗号分隔 |
| `-m, --memory` | 必填，单值广播到每卡，或与 device 等长列表 |
| `-c, --compute` | 可选，整数 1–100，单值或等长列表；100 表示不限 |
| `--name` | 可选可读名称，ID 始终唯一 |
| `--runtime-version` | 可选已安装 HAMi 构建 ID |
| `--allow-overcommit` | 明确允许超额逻辑登记，不能解除物理/软件限制 |
| `--mode local|node` | 显式覆盖配置；默认按配置，不可因 Agent 断线静默降级 |

内存语法：`g`/`GiB`、`m`/`MiB`、`k`/`KiB`、`B`，大小写不敏感；所有值换算为整数 bytes，1 GiB = 2^30 bytes。无单位、0、负值、重复设备、列表长度不匹配、超过单卡容量、无效 compute 均拒绝。百分比显存规格不作为首版必需功能。`--allow-overcommit` 只放行已知预算超额，不允许错误的设备映射或绕过不可用的节点登记。

计算策略：不带 `-c` 为 Shared（disable），任何 1–99 为 Capped（force）；多卡 mixed 100/受限值通过全局 force + 逐卡上限映射实现，前提是所选 Core 版本实测确认 100 无节流。首版不暴露 `default`/Elastic，避免承诺无 Monitor 下的弹性算力。

Shell 默认使用用户 SHELL（回退 `/bin/sh`），不修改用户 rc 文件。显示短资源域提示但不覆盖用户所有提示设置；退出后有后台成员时不立即释放。嵌套 `hmig run/shell` 或已有 HAMi 注入默认拒绝，避免覆盖父 Slice 的 cache 配额。`sudo`、ssh、清洗环境的启动器可能使进程级注入失效，应在 `doctor`/帮助中提示。

## 3. HAMi 注入流程

1. 验证目标设备、运行时兼容性、注入冲突与输入。
2. 解析索引为 UUID，确定 CUDA 实际枚举映射；选择固定 buildId。
3. 原子登记 Slice（Pending）并检查预算，生成唯一 Cache 路径和必需目录。
4. 构造环境：仅对子程序注入 `LD_PRELOAD`、`CUDA_REDIRECT`（适用版本）、`CUDA_VISIBLE_DEVICES`、逐卡 memory/SM limit、policy、cache path。原有兼容 preload 可保留顺序，未知冲突拒绝；清除继承的旧 HAMi 配额/缓存设置，不能修改宿主机全局环境。
5. 启动命令、绑定进程身份、转发信号并记录状态。失败回滚；后台成员继续计入。
6. 释放由资源域存活证据决定，不以单次命令退出或 Cache 暂未生成作为充分条件。

单卡示意环境（实际索引取决于上游版本和容器映射）：

```bash
CUDA_VISIBLE_DEVICES=GPU-example
LD_PRELOAD=/opt/hamig/runtimes/hami/verified-build/libvgpu.so
CUDA_REDIRECT=/opt/hamig/runtimes/hami/verified-build/libvgpu.so
CUDA_DEVICE_MEMORY_LIMIT=40g
CUDA_DEVICE_SM_LIMIT=30
GPU_CORE_UTILIZATION_POLICY=force
CUDA_DEVICE_MEMORY_SHARED_CACHE=/var/lib/hamig/slices/slc-example/usage.cache
```

HAMi README 要求独立使用时准备 `/tmp/vgpulock/`。必须针对锁定版本验证锁目录、并发安全和多进程统计；不能任意假设自定义 lock 路径可用。Cache 不复用其他 Slice 的文件，限制改变时新建资源域，不删除活跃 cache。运行时文件位于固定路径，禁止使用会被升级改变的 `current` 指针作为活 Slice 的动态库引用。

## 4. 安装和版本管理

- 本地用户安装无需修改驱动；系统/节点安装需要管理员权限。发布 `hamig`、可选 `hmig` 链接，以及宿主机可选的 `hamig-runtime`、`hamigd`。
- 运行时按上游 commit/目标架构/glibc 兼容基线构建。发布清单记录 SHA-256、构建来源、Cache ABI、受测 CUDA/Driver 组合；下载校验签名/哈希，支持外部已验证的 libvgpu 路径和本地编译。未验证版本标记 experimental，不默认选用。
- 不全局设置宿主机 `/etc/ld.so.preload`；进程级开发容器也不全局 preload。只有明确选择容器级 Slice 的目标容器才可能使用容器内文件注入（见 04）。
- `doctor` 检测显卡/驱动/NVML、MIG 模式、运行时依赖、glibc、Cache ABI、PID 可见性、路径权限、Agent 状态、已有 `/overrideEnv`/preload 冲突等。物理查询必须由未加载 HAMi 的观察器执行。检查报告支持不支持/未知而非伪造成功。
- 安装脚本不默认覆盖已有 alias、Docker 默认 Runtime 或 daemon 配置；升级不停止原生容器。发布前锁定上游许可证与 NOTICE，CI 生成可追溯 artifact。
