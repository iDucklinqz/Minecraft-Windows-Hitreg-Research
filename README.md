# Minecraft-Windows-Hitreg-Research

[![License: CC BY 4.0](https://img.shields.io/badge/Paper%20License-CC%20BY%204.0-blue.svg)](./LICENSE)
[![License: MIT](https://img.shields.io/badge/Code%20License-MIT-green.svg)](./LICENSE)
[![OS: Windows 10 & 11](https://img.shields.io/badge/OS-Windows%2010%20%7C%20Windows%2011-0078D6.svg)](#)
[![Minecraft: Java Edition](https://img.shields.io/badge/Minecraft-Java%201.8.9%20%E2%80%93%201.21%2B-62B47A.svg)](#)
[![Simulation: Monte Carlo N=100,000](https://img.shields.io/badge/Simulation-Monte%20Carlo%20(N%3D100%2C000)-orange.svg)](./simulation/mc_hitreg_sim.py)

> **操作系统级配置调优对《Minecraft: Java Edition》命中判定（Hitreg）与攻击博弈体验（Hit）的作用机理研究：基于 Windows 10 与 Windows 11 内核及网络栈的跨代对比分析**
>
> *OS-Level Configuration Tuning for Hit Registration and Combat Dynamics in Minecraft: Java Edition — A Cross-Generational Kernel, Graphics, Input, and Network Stack Study on Windows 10 and Windows 11*

📖 **[点击阅读完整科研论文全文 (`论文_Minecraft_Java优化器在Win10与Win11下优化Hitreg与Hit机制研究.md`)](./论文_Minecraft_Java优化器在Win10与Win11下优化Hitreg与Hit机制研究.md)**

---

## 研究简介（Overview）

在《Minecraft: Java Edition》竞技对抗（PvP）社区中，各类“Minecraft 优化器 / PvP Regedit / TCP Tweaker”长期缺乏计算机系统与网络协议工程层面的严谨实证检验。本研究在**严禁修改游戏客户端 `.jar` 字节码、JVM 参数与服务端逻辑**的纯操作系统配置约束下，完整解构了 Windows 10 与 Windows 11 从**光子显示合成 → HID 输入采集 → NT 内核时钟与异构核心调度 → JVM/Netty 多路复用唤醒 → `tcpip.sys`/`ndis.sys` 协议栈 → 20 TPS 服务端离散 Tick 仲裁与反作弊历史碰撞箱回溯**的端到端因果链。

### 四大核心发现

1. **传统注册表迷思证伪**：
   - MC `NetworkManager` 原生硬编码启用了 `ChannelOption.TCP_NODELAY`，注册表接口项 `TCPNoDelay=1` 在协议栈层面纯属冗余；
   - `AFD\Parameters\FastSendDatagramThreshold` 仅作用于无连接 UDP 数据报，对纯 TCP 流传输的 MC Java 版零作用；
   - `MMCSS` 下的 `SystemResponsiveness=0` 会因越界被 `mmcss.sys` 静默回退至默认值 `20`（合法生效极小值为十进制 `10`）。
2. **Windows 10 vs. Windows 11 跨代异化与反噬陷阱**：
   - **进程级时钟隔离**：Windows 11 隔离了 `NtSetTimerResolution` 请求，失焦或无边框遮挡时易退回 `15.625 ms` 节拍，需配置 `GlobalTimerResolutionRequests=1` 恢复全局亚毫秒级确定性；
   - **Java 8 回环管道与 Win11 `BBRv2` 耦合故障**：MC 1.8.9（Java 8 `WindowsSelectorImpl`）每次跨线程发送攻击包均通过 `127.0.0.1` TCP 回环唤醒 `select()`，在 Win11 下盲目启用 `CongestionProvider=bbr2` 而未关闭 `loopbacklargemtu` 会直接诱发严重的发包尾延迟尖峰（MC 1.21+ Java 21 `WEPollSelectorImpl` 因采用 `AF_UNIX` 域套接字对此免疫）；
   - **HPET 与禁缩放反模式**：`bcdedit /set useplatformclock true` 会令 JVM 高频调用的 `System.nanoTime()`（`QueryPerformanceCounter`）开销暴增约 50 倍；`autotuninglevel=disabled` 锁死 `64 KB` 接收窗口则会在区块并发加载时引发严重的单 TCP 流队头阻塞（HoL Blocking）。
3. **真实生效的四大操作系统优化路径**：
   - **显示合成层**：通过驱动层将 OpenGL 挂接至 **DXGI Flip-Model 交换链** 并激活 Windows 11 WDDM 3.1 **MPO 硬件独立翻转**（弥补内置“窗口化游戏优化”忽略纯 OpenGL 的盲区），削减 `10–14 ms` 视觉残影滞后；
   - **网卡卸载层**：禁用 **接收段合并（RSC）** 与自适应中断节流（ITR），消除入站 `S14`/`S12` 微小 TCP 段的硬件驻留突发抖动，保护客户端 3-Tick 线性插值平滑度；
   - **无线/有线 QoS 层**：通过 `New-NetQosPolicy` 为 `javaw.exe` 标记 **DSCP 46 (EF)**，在无线网卡硬件层自动跃迁至 **IEEE 802.11e WMM `AC_VO` 语音队列**（`CWmax` 由 `1023` 降至 `7`）；
   - **异构调度层**：P-Core 亲和性绑定与 MSI 中断分离，且在 Windows 11 上**保留 VBS/HVCI 安全防护即可捕获超过 `93%` 的优化总收益**。
4. **受控蒙特卡洛离散事件仿真验证（$`N = 100,000`$）**：
   - 在严格遵守服务端 `3.000 m` 距离不变量的前提下，科学调优将有线本地端到端均值延迟从 `24.10–26.16 ms` 降至 `7.83–8.90 ms`，横移“吞刀率（Ghost-Hit）”降低约一个数量级（1.21+ 下从 `11.5%–13.4%` 降至 `0.7%–1.2%`），对称冲刺对刀先手胜率由 `50.0%` 提升至 `67.4%–68.7%`（拥塞 Wi-Fi 下达 `74.9%–75.7%`）。

---

## 核心实验图表（Key Figures）

![图 1：本地全链路延迟分解与尾延迟特征](./figures/fig1_end_to_end_latency_breakdown.png)

![图 4：常见 Minecraft 优化器 14 项核心操作的单因素边际效应审计](./figures/fig4_tweak_effect_matrix.png)

> 更多实验图表（吞刀率、动态有效臂展恢复、对刀先手率与 W-Tap 击退反馈离散度）详见 [`./figures/`](./figures/) 及[论文正文第 6 章](./论文_Minecraft_Java优化器在Win10与Win11下优化Hitreg与Hit机制研究.md#6-离散事件蒙特卡洛仿真实验与量化评估)。

---

## 仓库目录结构（Repository Structure）

```text
Minecraft-Windows-Hitreg-Research/
├── 论文_Minecraft_Java优化器在Win10与Win11下优化Hitreg与Hit机制研究.md   # 论文完整正文与参考文献
├── figures/                                                             # 300 DPI 实验量化图表
│   ├── fig1_end_to_end_latency_breakdown.png
│   ├── fig2_ghost_hit_and_reach_degradation.png
│   ├── fig3_first_hit_and_wtap_advantage.png
│   └── fig4_tweak_effect_matrix.png
├── simulation/                                                          # 离散事件蒙特卡洛仿真器与原始输出
│   ├── mc_hitreg_sim.py
│   ├── results_table.csv
│   └── results_summary.json
├── scripts/                                                             # 非侵入式真机基线只读审计工具
│   └── Measure-MCHitregEnv.ps1
├── requirements.txt                                                     # Python 仿真环境依赖
├── CITATION.cff                                                         # 学术引用元数据
└── LICENSE                                                              # CC BY 4.0 (论文/图表) & MIT (代码)
```

---

## 快速复现指南（Quick Reproduction）

### 1. 复现蒙特卡洛仿真与全部图表

```bash
pip install -r requirements.txt
python simulation/mc_hitreg_sim.py
```

运行后将在 `simulation/` 下重新生成 `results_table.csv` 与 `results_summary.json`，并在 `figures/` 下输出全套 300 DPI 图表。

### 2. 运行本机 Windows 10 / 11 环境只读诊断脚本

本脚本**严格只读（零注册表/系统写入）**，用于检查当前机器的内核时钟隔离状态、VBS/HVCI、BCD `useplatformclock`、MMCSS 阈值、TCP 拥塞算法、网卡 RSC/中断节流及 QoS 策略：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Measure-MCHitregEnv.ps1
```

---

## 开源许可与学术引用（License & Citation）

- **论文正文与图表**：采用 [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/) 许可协议开源。
- **仿真代码与诊断脚本**：采用 [MIT License](./LICENSE) 许可协议开源。

如果您在研究、技术文章或开源工具中参考了本论文的结论或模型，欢迎按如下格式引用：

```bibtex
@misc{iducklinqz2026mchitreg,
  author       = {iDucklinqz},
  title        = {OS-Level Configuration Tuning for Hit Registration and Combat Dynamics in Minecraft: Java Edition — A Cross-Generational Kernel, Graphics, Input, and Network Stack Study on Windows 10 and Windows 11},
  year         = {2026},
  howpublished = {\url{https://github.com/iDucklinqz/Minecraft-Windows-Hitreg-Research}}
}
```
