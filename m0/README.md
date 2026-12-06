# M0 单卡实机测试包

在空闲的 Linux NVIDIA GPU 主机或已获得 GPU 的开发容器内运行。环境需要 Python 3.9+、支持 CUDA 的 PyTorch（设备属性须提供 UUID）、可执行的 nvidia-smi、与当前用户态环境兼容的候选 HAMi-core libvgpu.so，以及可写的 /tmp/vgpulock 和结果目录。直接使用上游库，无需安装 hmig 或注册 Docker Runtime。

先用 `nvidia-smi -L` 找到目标物理卡的完整 GPU UUID。使用原生 CUDA 环境，清除已有的 HAMi 注入、配额变量和自定义 CUDA allocator 配置。容器启动时应已暴露该卡。下面的路径和大写占位符需要替换为本机值。

```bash
python3 m0/run.py --collect-only
python3 m0/run.py --gpu GPU-FULL-UUID --core /absolute/path/libvgpu.so \
  --core-commit CORE_COMMIT --image IMAGE_DIGEST
```

默认基本配额为 1024 MiB。可用 `--quota-mib 512` 缩小，或者用 `--case T02` 单独复测。建议使用空闲整卡；基线要求至少有四倍基本配额另加 1024 MiB 的空闲显存。测试期间避免其他负载进出。控制进程通过独立的原生 PyTorch 子进程确认物理容量，并验证大于基本配额的分配在原生环境可行。

| 用例 | 实际检查 |
|---|---|
| T01 | PyTorch 查询到基本配额，先分配四分之一配额，再追加整个配额，预期得到 CUDA OOM。 |
| T02 | 同卡同时保留两个进程，以不同 Cache 文件分别施加一倍和两倍配额。A 触顶后，B 仍能分配超过 A 上限的显存，然后也在追加分配时触顶。第三个原生进程检查物理容量。 |
| T03 | 两个独立启动的 Python 解释器共享同一 Cache。A 持有约 60% 配额时，B 先成功小额分配，再申请 50%，预期聚合用量触顶。该用例覆盖独立 exec worker。框架自身的 spawn/fork、多 worker 生命周期仍需专项验证。 |

每次生成独立的 `m0-results/run-*/`，可用 `--output-parent` 指定父目录。阅读 report.md 查看结论，report.json 保存环境、库哈希、调用参数、原生及受限容量、分配结果、异常消息和各用例结束前的物理显存快照；同目录保留各进程 stderr 和 Cache 样本。镜像标识与上游 commit 由操作者提供。退出码 0 表示所选用例全通过或仅采集完成；1 表示有用例失败；2 表示前置条件不足。仅采集模式无需安装 PyTorch，可用于无 GPU 机器，报告中的 NOT_RUN 表示尚无实机结论。
