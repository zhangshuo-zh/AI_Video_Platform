# Colab 视频实验会话复用

- 状态：历史留档（竹影 LTX 实验会话记录）。平台配置与生产能力的当前口径见[系统使用说明书](../系统使用说明书.md)和[发布基线](../发布基线.md)。

竹影 LTX 画质实验的 GPU 启动入口默认优先复用本项目的专用实例。最后一批渲染进程退出后，连续空闲 60 分钟就向 Colab 请求释放。任务失败也会进入倒计时。明确结束实验时，可以提前释放空闲实例。

## 实验操作

进入 `deliverables/竹影LTX画质-20261224`，执行以下只读检查。

```zsh
source env.zsh
source ../../tools/colab_video.zsh
colab_batch check
colab_batch probe
```

- `check` 核对本地实验包、分片和清单。`probe` 返回 0 表示找到本项目实例，返回 2 表示没有已分配的 GPU。无法确认归属或有多台 GPU 时会中止。
- `colab_batch status` 查看当前批次及状态更新时间。`colab_batch collect` 恢复取片，按清单及 SHA-256 校验结果。查询、下载和本地断网都不会重置倒计时。
- 已获准运行实验时，原启动脚本如 `zsh launch.zsh` 会先检查可复用的实例。仅在没有 GPU 时才走申请流程。新批次必须等上一批退出。需要限定卡型时可在复用检查和提交时传入 `--gpu`。
- `colab_batch stop` 提前释放本批所属的空闲实例并核对会话列表。最后用 `swordcli usage` 复查用量。上传、排队和运行中的任务受保护。上传中断且未提交的批次从预留开始计时，满 60 分钟自动请求释放。
- 新的同格式实验目录应在 `source env.zsh` 后加载 `../../tools/colab_video.zsh` 并执行 `reuse_colab_or_allocate`。只有新申请且已确认归属和卡型的专用 GPU 才调用 `colab_batch new`。取片脚本用 `colab_batch collect`，不要在成功后自动执行旧的 `bridge stop`。

## 计时和费用

云端监督进程在当前批次退出后开始计时。新任务在到期前预留实例会接替旧批次，等新任务退出后重新计时。模型缓存在同一实例内共用，云端输入和成片按批次分开。实例回收后临时文件可能丢失，成片应及时取回。本机 `.out/colab-video/owner.json` 仅保存实例标识摘要和批次号。

此规则只覆盖接入该脚本的专用 GPU。手动笔记本、其他实验目录和 CPU 会话各自管理。请勿在同一实例上另开独立任务，计时器无法识别这些工作。保持分配可能消耗算力额度。脚本不发送保活请求，[Colab 资源限制](https://research.google.com/colaboratory/faq.html)仍然适用。平台可能提前回收，监督进程异常或释放失败也可能延迟回收。释放请求出错时监督进程每 30 秒重试，最终以 Colab 会话列表和用量为准。

## 离线回归

在项目根目录执行 `python3 -m unittest discover -s tools -p test_colab_idle.py -v`。该测试不申请实例。
