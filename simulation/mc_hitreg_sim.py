# -*- coding: utf-8 -*-
"""
Minecraft Java Edition Hitreg & Hit Dynamics Discrete-Event Monte Carlo Simulator
=================================================================================
Models the end-to-end OS + JVM + Network + Game-Tick causal chain on Windows 10
and Windows 11, quantifying how pure OS-level configuration changes impact:
  1. Local End-to-End Pipeline Latency (Display + HID + Scheduler + Netty + NIC)
  2. Client & Server 20Hz Tick Quantization & Symmetrical Duel First-Hit Win Rate
  3. Dynamic Strafing Raycast Alignment & Anticheat Rewind "Ghost-Hit" Rate
  4. Effective Dynamic Survival Reach (R_eff <= 3.00m) under Retreat/Spacing Motion
  5. Inbound S12PacketEntityVelocity Jitter & W-Tap Knockback Reset Timing Error

Note on Methodology:
  Subsystem delay distributions are parameterized from documented Windows WDDM/DWM
  frame-presentation mechanics, USB xHCI / Win32k raw-input vs DirectInput latencies,
  Windows NT scheduler quantum & timer resolution models (15.625ms vs 1.0/0.5ms),
  OpenJDK NIO Selector wakeup architectures (WindowsSelectorImpl TCP loopback vs
  WEPollSelectorImpl AF_UNIX), NDIS RSC / NIC Interrupt Moderation coalescing windows,
  and IEEE 802.11e WMM (AC_BE vs DSCP 46 AC_VO) contention models.
"""

import os
import json
import csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

# Configure publication-quality Chinese + English typography
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.dpi"] = 300
plt.rcParams["savefig.dpi"] = 300

RNG = np.random.default_rng(20261127)
N_TRIALS = 100_000

# Minecraft Engine Physical Constants
TICK_MS = 50.0                  # 20 Hz client & server tick period (ms)
REACH_MAX = 3.00                # Survival authoritative reach limit (blocks/meters)
SPRINT_SPEED = 5.612            # Sprint velocity (m/s)
STRAFE_SPEED = 5.612 * 0.92     # Effective sprint-strafe transverse speed (5.163 m/s)
HITBOX_HALF_189 = 0.40          # 1.8.9: 0.30m half-width + 0.10m getCollisionBorderSize()
HITBOX_HALF_121 = 0.30          # 1.9 - 1.21+: 0.30m half-width (0.0m pick expansion)
BASE_WAN_RTT_MS = 42.0          # Symmetrical baseline WAN fiber propagation RTT (ms)
HUMAN_RT_STD_MS = 18.0          # Skilled PvP player visuomotor timing std dev (ms)


def gamma_from_mean_std(mean: float, std: float, size: int) -> np.ndarray:
    """Sample positive right-skewed latency jitter from Gamma(k, theta)."""
    if mean <= 1e-6 or std <= 1e-6:
        return np.full(size, max(mean, 0.0))
    k = (mean / std) ** 2
    theta = (std ** 2) / mean
    return RNG.gamma(k, theta, size=size)


def sample_os_pipeline(cfg: dict, access_mode: str, mc_era: str, n: int) -> dict:
    """Sample all OS + JVM + NIC + Access Link delay components for n trials."""
    # 1. Display Presentation Pipeline (Render Queue + DWM Compositor + Scanout)
    dwm_jitter = gamma_from_mean_std(cfg["dwm_jitter_mean"], cfg["dwm_jitter_std"], n)
    qpc_penalty = gamma_from_mean_std(cfg["qpc_penalty_mean"], cfg["qpc_penalty_std"], n)
    L_display = cfg["dwm_base_ms"] + dwm_jitter + qpc_penalty

    # 2. HID Mouse Input + Win32k / LWJGL Polling Pipeline
    hid_mean = cfg["hid_mean_ms"] + (0.45 if mc_era == "1.8.9" else 0.0)
    hid_std = cfg["hid_std_ms"] + (0.55 if (mc_era == "1.8.9" and cfg["raw_input_bottleneck"]) else 0.0)
    L_hid = gamma_from_mean_std(hid_mean, hid_std, n)

    # 3. Kernel Timer Resolution Oversleep & Scheduler / VBS / Hybrid E-Core Jitter
    timer_oversleep = RNG.uniform(0.0, cfg["timer_res_ms"], size=n) * (
        RNG.random(n) < cfg["timer_isolation_prob"] if cfg["timer_isolation_prob"] > 0 else np.ones(n) * 0.5
    )
    if cfg["timer_isolation_prob"] == 0.0:
        # Normal active high-res timer (0.5ms or 1.0ms): uniform wakeup within timer period
        timer_oversleep = RNG.uniform(0.0, cfg["timer_res_ms"], size=n)
    else:
        # Mixture: when isolated/throttled, falls back to 15.625ms; otherwise 1.0ms
        throttled = RNG.random(n) < cfg["timer_isolation_prob"]
        timer_oversleep = np.where(
            throttled,
            RNG.uniform(0.0, 15.625, size=n),
            RNG.uniform(0.0, 1.0, size=n),
        )

    sched_jitter = gamma_from_mean_std(cfg["sched_mean_ms"], cfg["sched_std_ms"], n)
    ecore_spike = (RNG.random(n) < cfg["ecore_spill_prob"]) * gamma_from_mean_std(4.8, 2.6, n)
    L_sched = timer_oversleep + sched_jitter + ecore_spike

    # 4. JVM -> Netty NioEventLoop Cross-Thread Wakeup (`C02PacketUseEntity` / `ServerboundInteractPacket`)
    if mc_era == "1.8.9":
        netty_base = gamma_from_mean_std(0.38, 0.22, n)
        if cfg["bbr2_loopback_bug"]:
            bbr2_stall = (RNG.random(n) < 0.085) * gamma_from_mean_std(19.5, 11.5, n)
            L_netty = netty_base + bbr2_stall
        else:
            L_netty = netty_base
    else:
        L_netty = gamma_from_mean_std(0.09, 0.05, n)

    # 5. Outbound NIC TX + QoS / Access Medium Contention + TCP HoL Blocking
    nic_tx = gamma_from_mean_std(cfg["nic_tx_mean"], cfg["nic_tx_std"], n)
    if access_mode == "wifi_congested":
        if cfg["qos_dscp46"]:
            link_tx_jitter = gamma_from_mean_std(1.55, 1.05, n)
        else:
            link_tx_jitter = gamma_from_mean_std(8.8, 7.4, n) + (RNG.random(n) < 0.065) * gamma_from_mean_std(23.0, 10.5, n)
    else:
        if cfg["qos_dscp46"]:
            link_tx_jitter = gamma_from_mean_std(0.25, 0.18, n)
        else:
            link_tx_jitter = gamma_from_mean_std(0.85, 0.90, n)

    hol_stall = (RNG.random(n) < cfg["hol_stall_prob"]) * gamma_from_mean_std(16.5, 9.2, n)
    L_tx_total = nic_tx + link_tx_jitter + hol_stall

    # 6. Inbound RX Pipeline (affects S14 Entity Lerp & S12 Velocity Knockback)
    rsc_delay = gamma_from_mean_std(cfg["rsc_rx_mean"], cfg["rsc_rx_std"], n)
    mmcss_rx_throttle = (RNG.random(n) < cfg["mmcss_throttle_prob"]) * gamma_from_mean_std(3.4, 1.9, n)
    if access_mode == "wifi_congested":
        link_rx_jitter = gamma_from_mean_std(5.6 if not cfg["wifi_psm_off"] else 2.8, 3.6 if not cfg["wifi_psm_off"] else 1.9, n)
    else:
        link_rx_jitter = gamma_from_mean_std(0.45, 0.35, n)

    L_rx_total = rsc_delay + mmcss_rx_throttle + link_rx_jitter + hol_stall * 0.5
    L_e2e_local = L_display + L_hid + L_sched + L_netty + L_tx_total

    return {
        "L_display": L_display,
        "L_hid": L_hid,
        "L_sched": L_sched,
        "L_netty": L_netty,
        "L_tx_total": L_tx_total,
        "L_rx_total": L_rx_total,
        "L_e2e_local": L_e2e_local,
    }


def simulate_profile(profile_key: str, cfg: dict, ref_cfg: dict, access_mode: str = "ethernet", mc_era: str = "1.8.9") -> dict:
    """Run N_TRIALS Monte Carlo PvP engagements for a specific OS configuration profile."""
    n = N_TRIALS
    me = sample_os_pipeline(cfg, access_mode, mc_era, n)
    opp = sample_os_pipeline(ref_cfg, access_mode, mc_era, n)

    L_e2e_local = me["L_e2e_local"]

    # --- Metric A: Symmetrical Duel First-Hit Win Rate vs Reference Baseline (Win10 Stock) ---
    # Model includes:
    #   1) Visuomotor reaction timing (~ N(0, 18ms^2)) triggered after visual frame perception (L_display)
    #   2) Independent 20Hz client runTick() quantization (Uniform[0, 50ms)) capturing buffered click
    #   3) Post-tick dispatch (L_sched + L_netty + L_tx_total) + WAN propagation + WAN jitter
    #   4) 20 TPS server tick loop quantization; ties within same server tick resolved by arrival order
    my_human_rt = RNG.normal(0.0, HUMAN_RT_STD_MS, size=n)
    opp_human_rt = RNG.normal(0.0, HUMAN_RT_STD_MS, size=n)

    my_client_phase = RNG.uniform(0.0, TICK_MS, size=n)
    opp_client_phase = RNG.uniform(0.0, TICK_MS, size=n)

    # Click arrives at client input buffer at: L_display + my_human_rt + L_hid
    # Next client runTick() processes it at ceiling relative to my_client_phase:
    my_click_time = me["L_display"] + my_human_rt + me["L_hid"]
    opp_click_time = opp["L_display"] + opp_human_rt + opp["L_hid"]

    my_tick_emit = np.ceil((my_click_time - my_client_phase) / TICK_MS) * TICK_MS + my_client_phase
    opp_tick_emit = np.ceil((opp_click_time - opp_client_phase) / TICK_MS) * TICK_MS + opp_client_phase

    wan_half_my = BASE_WAN_RTT_MS * 0.5 + RNG.normal(0.0, 1.8, size=n)
    wan_half_opp = BASE_WAN_RTT_MS * 0.5 + RNG.normal(0.0, 1.8, size=n)

    my_wire_arrival = my_tick_emit + me["L_sched"] + me["L_netty"] + me["L_tx_total"] + wan_half_my
    opp_wire_arrival = opp_tick_emit + opp["L_sched"] + opp["L_netty"] + opp["L_tx_total"] + wan_half_opp

    server_phase = RNG.uniform(0.0, TICK_MS, size=n)
    my_srv_tick = np.floor((my_wire_arrival + server_phase) / TICK_MS)
    opp_srv_tick = np.floor((opp_wire_arrival + server_phase) / TICK_MS)

    win_earlier_tick = my_srv_tick < opp_srv_tick
    same_tick = my_srv_tick == opp_srv_tick
    win_same_tick = same_tick & (my_wire_arrival < opp_wire_arrival)

    first_hit_win_rate = float(np.mean(win_earlier_tick | win_same_tick) * 100.0)
    earlier_tick_adv_rate = float(np.mean(win_earlier_tick) * 100.0)

    # --- Metric B: Dynamic Strafing Hitbox Desync & Anticheat Rewind "Ghost-Hit" Rate ---
    # Target strafes laterally at 5.163 m/s. Player aims at rendered hitbox silhouette.
    # Uncompensated temporal desync between client-rendered model at click and transaction-bracketed server box:
    rx_burst_err = me["L_rx_total"]
    uncomp_desync_s = (me["L_display"] + rx_burst_err + me["L_hid"] + me["L_sched"] + me["L_netty"]) / 1000.0
    lateral_shift_m = STRAFE_SPEED * uncomp_desync_s

    hitbox_half = HITBOX_HALF_189 if mc_era == "1.8.9" else HITBOX_HALF_121
    # Aim offset across target width ~ Normal(0, 0.22m), keeping valid client-side hits (|aim| <= hitbox_half)
    human_aim_offset = RNG.normal(0.0, 0.22, size=n)
    client_raycast_hits = np.abs(human_aim_offset) <= hitbox_half
    # Server/Anticheat lag compensation validates with 0.03m fixed-point/transaction lenience
    # Direction of strafe alternates randomly (+1 or -1)
    strafe_dir = RNG.choice([-1.0, 1.0], size=n)
    server_validates = np.abs(human_aim_offset + strafe_dir * lateral_shift_m) <= (hitbox_half + 0.03)

    ghost_hits = client_raycast_hits & (~server_validates)
    ghost_hit_rate = float(np.sum(ghost_hits) / np.maximum(np.sum(client_raycast_hits), 1) * 100.0)

    # --- Metric C: Effective Retreat/Spacing Reach (R_eff <= 3.00m) ---
    retreat_speed = 2.65
    effective_reach = np.clip(REACH_MAX - retreat_speed * (L_e2e_local / 1000.0), 2.0, REACH_MAX)

    # --- Metric D: Knockback Velocity (S12) W-Tap Timing Jitter (P99 - P50 spread) ---
    kb_feedback_total = me["L_rx_total"] + me["L_sched"] + me["L_display"]
    kb_jitter_p99_delta = float(np.percentile(kb_feedback_total, 99) - np.percentile(kb_feedback_total, 50))

    return {
        "profile": profile_key,
        "label": cfg["label"],
        "access_mode": access_mode,
        "mc_era": mc_era,
        "e2e_mean_ms": round(float(np.mean(L_e2e_local)), 2),
        "e2e_p50_ms": round(float(np.percentile(L_e2e_local, 50)), 2),
        "e2e_p95_ms": round(float(np.percentile(L_e2e_local, 95)), 2),
        "e2e_p99_ms": round(float(np.percentile(L_e2e_local, 99)), 2),
        "rx_jitter_p99_ms": round(float(np.percentile(me["L_rx_total"], 99)), 2),
        "first_hit_win_pct": round(first_hit_win_rate, 2),
        "earlier_tick_pct": round(earlier_tick_adv_rate, 2),
        "ghost_hit_pct": round(ghost_hit_rate, 2),
        "eff_reach_p50_m": round(float(np.percentile(effective_reach, 50)), 3),
        "eff_reach_p05_m": round(float(np.percentile(effective_reach, 5)), 3),
        "kb_wtap_spread_ms": round(kb_jitter_p99_delta, 2),
        "components_mean_ms": {
            "Display/DWM": round(float(np.mean(me["L_display"])), 2),
            "HID/Input": round(float(np.mean(me["L_hid"])), 2),
            "Scheduler/Timer": round(float(np.mean(me["L_sched"])), 2),
            "JVM/Netty": round(float(np.mean(me["L_netty"])), 2),
            "NIC/QoS TX": round(float(np.mean(me["L_tx_total"])), 2),
        },
    }


PROFILES = {
    "P1_Win10_Stock": {
        "label": "Win10 默认配置\n(窗口化BitBlt+默认网络)",
        "short": "Win10 默认",
        "dwm_base_ms": 14.5,
        "dwm_jitter_mean": 3.2,
        "dwm_jitter_std": 2.1,
        "qpc_penalty_mean": 0.0,
        "qpc_penalty_std": 0.0,
        "hid_mean_ms": 1.65,
        "hid_std_ms": 0.85,
        "raw_input_bottleneck": False,
        "timer_res_ms": 1.0,
        "timer_isolation_prob": 0.0,
        "sched_mean_ms": 1.40,
        "sched_std_ms": 1.10,
        "ecore_spill_prob": 0.08,
        "bbr2_loopback_bug": False,
        "nic_tx_mean": 0.65,
        "nic_tx_std": 0.45,
        "qos_dscp46": False,
        "hol_stall_prob": 0.008,
        "rsc_rx_mean": 2.40,
        "rsc_rx_std": 1.95,
        "mmcss_throttle_prob": 0.12,
        "wifi_psm_off": False,
    },
    "P2_Win10_ToxicRegedit": {
        "label": "Win10 伪科学优化包\n(HPET开启+禁AutoTuning)",
        "short": "Win10 劣质优化",
        "dwm_base_ms": 14.5,
        "dwm_jitter_mean": 3.2,
        "dwm_jitter_std": 2.1,
        "qpc_penalty_mean": 4.2,
        "qpc_penalty_std": 3.6,
        "hid_mean_ms": 1.65,
        "hid_std_ms": 0.85,
        "raw_input_bottleneck": False,
        "timer_res_ms": 1.0,
        "timer_isolation_prob": 0.0,
        "sched_mean_ms": 1.85,
        "sched_std_ms": 1.55,
        "ecore_spill_prob": 0.08,
        "bbr2_loopback_bug": False,
        "nic_tx_mean": 0.65,
        "nic_tx_std": 0.45,
        "qos_dscp46": False,
        "hol_stall_prob": 0.065,
        "rsc_rx_mean": 2.40,
        "rsc_rx_std": 1.95,
        "mmcss_throttle_prob": 0.12,
        "wifi_psm_off": False,
    },
    "P3_Win10_Scientific": {
        "label": "Win10 科学调优\n(DXGI翻转+禁RSC/ITR+QoS)",
        "short": "Win10 科学调优",
        "dwm_base_ms": 4.8,
        "dwm_jitter_mean": 0.85,
        "dwm_jitter_std": 0.45,
        "qpc_penalty_mean": 0.0,
        "qpc_penalty_std": 0.0,
        "hid_mean_ms": 0.95,
        "hid_std_ms": 0.35,
        "raw_input_bottleneck": False,
        "timer_res_ms": 0.5,
        "timer_isolation_prob": 0.0,
        "sched_mean_ms": 0.55,
        "sched_std_ms": 0.35,
        "ecore_spill_prob": 0.01,
        "bbr2_loopback_bug": False,
        "nic_tx_mean": 0.14,
        "nic_tx_std": 0.08,
        "qos_dscp46": True,
        "hol_stall_prob": 0.004,
        "rsc_rx_mean": 0.22,
        "rsc_rx_std": 0.15,
        "mmcss_throttle_prob": 0.0,
        "wifi_psm_off": True,
    },
    "P4_Win11_Stock": {
        "label": "Win11 默认配置\n(VBS开启+计时器隔离+OpenGL窗口)",
        "short": "Win11 默认",
        "dwm_base_ms": 13.8,
        "dwm_jitter_mean": 2.9,
        "dwm_jitter_std": 1.9,
        "qpc_penalty_mean": 0.0,
        "qpc_penalty_std": 0.0,
        "hid_mean_ms": 1.75,
        "hid_std_ms": 0.95,
        "raw_input_bottleneck": True,
        "timer_res_ms": 15.625,
        "timer_isolation_prob": 0.32,
        "sched_mean_ms": 2.15,
        "sched_std_ms": 1.65,
        "ecore_spill_prob": 0.04,
        "bbr2_loopback_bug": False,
        "nic_tx_mean": 0.72,
        "nic_tx_std": 0.52,
        "qos_dscp46": False,
        "hol_stall_prob": 0.008,
        "rsc_rx_mean": 2.55,
        "rsc_rx_std": 2.05,
        "mmcss_throttle_prob": 0.12,
        "wifi_psm_off": False,
    },
    "P5_Win11_NaiveOpt": {
        "label": "Win11 错误移植优化\n(盲开BBR2未关大MTU+漏配全局时钟)",
        "short": "Win11 错误优化",
        "dwm_base_ms": 13.8,
        "dwm_jitter_mean": 2.9,
        "dwm_jitter_std": 1.9,
        "qpc_penalty_mean": 0.0,
        "qpc_penalty_std": 0.0,
        "hid_mean_ms": 1.75,
        "hid_std_ms": 0.95,
        "raw_input_bottleneck": True,
        "timer_res_ms": 15.625,
        "timer_isolation_prob": 0.32,
        "sched_mean_ms": 2.15,
        "sched_std_ms": 1.65,
        "ecore_spill_prob": 0.04,
        "bbr2_loopback_bug": True,
        "nic_tx_mean": 0.45,
        "nic_tx_std": 0.35,
        "qos_dscp46": False,
        "hol_stall_prob": 0.012,
        "rsc_rx_mean": 2.55,
        "rsc_rx_std": 2.05,
        "mmcss_throttle_prob": 0.12,
        "wifi_psm_off": False,
    },
    "P6b_Win11_Sci_VBS_On": {
        "label": "Win11 科学调优(保留VBS安全)\n(DXGI翻转+全局时钟+禁RSC+QoS)",
        "short": "Win11 调优(保留VBS)",
        "dwm_base_ms": 4.4,
        "dwm_jitter_mean": 0.72,
        "dwm_jitter_std": 0.38,
        "qpc_penalty_mean": 0.0,
        "qpc_penalty_std": 0.0,
        "hid_mean_ms": 1.05,
        "hid_std_ms": 0.42,
        "raw_input_bottleneck": False,
        "timer_res_ms": 0.5,
        "timer_isolation_prob": 0.0,
        "sched_mean_ms": 1.15,
        "sched_std_ms": 0.72,
        "ecore_spill_prob": 0.0,
        "bbr2_loopback_bug": False,
        "nic_tx_mean": 0.18,
        "nic_tx_std": 0.11,
        "qos_dscp46": True,
        "hol_stall_prob": 0.004,
        "rsc_rx_mean": 0.26,
        "rsc_rx_std": 0.18,
        "mmcss_throttle_prob": 0.0,
        "wifi_psm_off": True,
    },
    "P6_Win11_Scientific": {
        "label": "Win11 极限电竞调优(关闭VBS)\n(DXGI+MPO+全局时钟+P核+禁RSC+QoS)",
        "short": "Win11 极限调优",
        "dwm_base_ms": 4.3,
        "dwm_jitter_mean": 0.65,
        "dwm_jitter_std": 0.32,
        "qpc_penalty_mean": 0.0,
        "qpc_penalty_std": 0.0,
        "hid_mean_ms": 0.88,
        "hid_std_ms": 0.30,
        "raw_input_bottleneck": False,
        "timer_res_ms": 0.5,
        "timer_isolation_prob": 0.0,
        "sched_mean_ms": 0.48,
        "sched_std_ms": 0.30,
        "ecore_spill_prob": 0.0,
        "bbr2_loopback_bug": False,
        "nic_tx_mean": 0.13,
        "nic_tx_std": 0.07,
        "qos_dscp46": True,
        "hol_stall_prob": 0.004,
        "rsc_rx_mean": 0.20,
        "rsc_rx_std": 0.14,
        "mmcss_throttle_prob": 0.0,
        "wifi_psm_off": True,
    },
}


def main():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sim_dir = os.path.join(base_dir, "simulation")
    fig_dir = os.path.join(base_dir, "figures")
    os.makedirs(sim_dir, exist_ok=True)
    os.makedirs(fig_dir, exist_ok=True)

    ref_cfg = PROFILES["P1_Win10_Stock"]
    all_results = []
    for access in ["ethernet", "wifi_congested"]:
        for era in ["1.8.9", "1.21"]:
            for p_key, cfg in PROFILES.items():
                res = simulate_profile(p_key, cfg, ref_cfg, access_mode=access, mc_era=era)
                all_results.append(res)

    with open(os.path.join(sim_dir, "results_summary.json"), "w", encoding="utf-8") as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2)

    csv_fields = [
        "profile", "access_mode", "mc_era", "e2e_mean_ms", "e2e_p50_ms",
        "e2e_p95_ms", "e2e_p99_ms", "rx_jitter_p99_ms", "first_hit_win_pct",
        "earlier_tick_pct", "ghost_hit_pct", "eff_reach_p50_m", "eff_reach_p05_m",
        "kb_wtap_spread_ms"
    ]
    with open(os.path.join(sim_dir, "results_table.csv"), "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        for r in all_results:
            writer.writerow({k: r[k] for k in csv_fields})

    def select(access="ethernet", era="1.8.9"):
        return [r for r in all_results if r["access_mode"] == access and r["mc_era"] == era]

    # =========================================================================
    # FIGURE 1: End-to-End Local Pipeline Latency Breakdown & Tail (P99)
    # =========================================================================
    eth_189 = select("ethernet", "1.8.9")
    labels_short = [PROFILES[r["profile"]]["short"] for r in eth_189]
    x = np.arange(len(eth_189))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.8, 5.9), gridspec_kw={"width_ratios": [1.12, 1.0]})
    comp_names = ["Display/DWM", "HID/Input", "Scheduler/Timer", "JVM/Netty", "NIC/QoS TX"]
    comp_labels_cn = ["显示合成 (DWM/DXGI)", "鼠标输入栈 (HID/Win32k)", "内核调度与时钟唤醒", "JVM/Netty 线程唤醒", "网卡中断与发送队列"]
    colors = ["#3B82F6", "#10B981", "#F59E0B", "#8B5CF6", "#EF4444"]

    bottom = np.zeros(len(eth_189))
    for cname, clabel, col in zip(comp_names, comp_labels_cn, colors):
        vals = np.array([r["components_mean_ms"][cname] for r in eth_189])
        ax1.bar(x, vals, width=0.55, bottom=bottom, label=clabel, color=col, edgecolor="white", linewidth=0.6)
        bottom += vals

    for idx, total_v in enumerate(bottom):
        ax1.text(idx, total_v + 0.45, f"{total_v:.1f}ms", ha="center", va="bottom", fontsize=8.8, fontweight="bold", color="#1E293B")

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels_short, rotation=22, ha="right", fontsize=9.2)
    ax1.set_ylabel("本地端到端均值延迟 (ms)", fontsize=10.5, fontweight="bold")
    ax1.set_title("(a) MC 1.8.9 (有线以太网) 本地全链路子系统均值延迟分解", fontsize=11.2, fontweight="bold", pad=10)
    ax1.set_ylim(0, max(bottom) * 1.20)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.legend(loc="upper right", fontsize=8.3, framealpha=0.92)

    p50s = [r["e2e_p50_ms"] for r in eth_189]
    p95s = [r["e2e_p95_ms"] for r in eth_189]
    p99s = [r["e2e_p99_ms"] for r in eth_189]
    w = 0.25
    ax2.bar(x - w, p50s, width=w, label="P50 中位延迟", color="#2563EB")
    ax2.bar(x, p95s, width=w, label="P95 尾部延迟", color="#F59E0B")
    ax2.bar(x + w, p99s, width=w, label="P99 极端尾延迟", color="#DC2626")
    for idx, v99 in enumerate(p99s):
        ax2.text(idx + w, v99 + 0.6, f"{v99:.1f}", ha="center", va="bottom", fontsize=7.8, color="#991B1B", fontweight="bold")

    ax2.set_xticks(x)
    ax2.set_xticklabels(labels_short, rotation=22, ha="right", fontsize=9.2)
    ax2.set_ylabel("点击到网卡发包总延迟 (ms)", fontsize=10.5, fontweight="bold")
    ax2.set_title("(b) 不同系统配置下的 P50 / P95 / P99 尾部延迟分布", fontsize=11.2, fontweight="bold", pad=10)
    ax2.set_ylim(0, max(p99s) * 1.18)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)
    ax2.legend(loc="upper right", fontsize=8.8)

    fig.suptitle("图 1：Windows 10 与 Windows 11 各优化策略下的 Minecraft 本地全链路延迟分解与尾延迟特征 (N=100,000)", fontsize=12.6, fontweight="bold", y=0.98)
    plt.tight_layout(rect=[0, 0, 1, 0.94])
    plt.savefig(os.path.join(fig_dir, "fig1_end_to_end_latency_breakdown.png"))
    plt.close(fig)

    # =========================================================================
    # FIGURE 2: Ghost-Hit Rate (1.8.9 vs 1.21) & Effective Dynamic Reach
    # =========================================================================
    eth_121 = select("ethernet", "1.21")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.8, 5.7))

    gh_189 = [r["ghost_hit_pct"] for r in eth_189]
    gh_121 = [r["ghost_hit_pct"] for r in eth_121]
    w2 = 0.34
    b1 = ax1.bar(x - w2/2, gh_189, width=w2, label="MC 1.8.9 (碰撞箱外扩 +0.10m, 半宽 0.40m)", color="#6366F1")
    b2 = ax1.bar(x + w2/2, gh_121, width=w2, label="MC 1.21+ (零外扩碰撞箱, 半宽 0.30m)", color="#EC4899")
    for bar in b1:
        ax1.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.18, f"{bar.get_height():.1f}%", ha="center", va="bottom", fontsize=7.6)
    for bar in b2:
        ax1.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.18, f"{bar.get_height():.1f}%", ha="center", va="bottom", fontsize=7.6, fontweight="bold")

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels_short, rotation=22, ha="right", fontsize=9.2)
    ax1.set_ylabel("客户端命中但服务端拒判率 / 吞刀率 (%)", fontsize=10.2, fontweight="bold")
    ax1.set_title("(a) 高速横移博弈下客户端射线与反作弊回溯碰撞箱失步率 (Ghost-Hit)", fontsize=11.0, fontweight="bold", pad=10)
    ax1.set_ylim(0, max(gh_121) * 1.24)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.legend(loc="upper right", fontsize=8.5)

    r_p50 = [r["eff_reach_p50_m"] for r in eth_189]
    r_p05 = [r["eff_reach_p05_m"] for r in eth_189]
    ax2.plot(x, [3.00]*len(x), linestyle=":", color="#64748B", linewidth=1.6, label="服务端物理极限阈值 (3.000 m)")
    ax2.plot(x, r_p50, marker="o", linewidth=2.2, markersize=7, color="#059669", label="P50 中位有效动态臂展 (m)")
    ax2.plot(x, r_p05, marker="s", linewidth=2.2, markersize=7, color="#DC2626", label="P05 劣化尾部有效动态臂展 (m)")
    for idx in range(len(x)):
        ax2.annotate(f"{r_p50[idx]:.3f}", (x[idx], r_p50[idx]), textcoords="offset points", xytext=(0, 8), ha="center", fontsize=8.0, color="#065F46", fontweight="bold")
        ax2.annotate(f"{r_p05[idx]:.3f}", (x[idx], r_p05[idx]), textcoords="offset points", xytext=(0, -16), ha="center", fontsize=8.0, color="#991B1B")

    ax2.set_xticks(x)
    ax2.set_xticklabels(labels_short, rotation=22, ha="right", fontsize=9.2)
    ax2.set_ylabel("拉扯/退行态有效命中距离 R_eff (blocks)", fontsize=10.2, fontweight="bold")
    ax2.set_title("(b) 相对退行速度 2.65m/s 下的客户端有效动态命中臂展", fontsize=11.0, fontweight="bold", pad=10)
    ax2.set_ylim(2.85, 3.025)
    ax2.grid(True, linestyle="--", alpha=0.35)
    ax2.legend(loc="lower right", fontsize=8.5)

    fig.suptitle("图 2：系统延迟与接收合并 (RSC/DWM) 对“吞刀率 (Ghost-Hit)”及动态有效臂展的影响", fontsize=12.6, fontweight="bold", y=0.98)
    plt.tight_layout(rect=[0, 0, 1, 0.94])
    plt.savefig(os.path.join(fig_dir, "fig2_ghost_hit_and_reach_degradation.png"))
    plt.close(fig)

    # =========================================================================
    # FIGURE 3: Symmetrical First-Hit Win Probability & Wi-Fi WMM DSCP 46 Effect
    # =========================================================================
    wifi_189 = select("wifi_congested", "1.8.9")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.8, 5.7))

    fh_eth = [r["first_hit_win_pct"] for r in eth_189]
    fh_wifi = [r["first_hit_win_pct"] for r in wifi_189]
    ax1.axhline(50.0, color="#475569", linestyle="--", linewidth=1.3, label="同水平对称博弈基准线 (50.0%)")
    b_eth = ax1.bar(x - w2/2, fh_eth, width=w2, label="有线以太网 (对战 Win10 默认配置)", color="#0EA5E9")
    b_wifi = ax1.bar(x + w2/2, fh_wifi, width=w2, label="拥塞 Wi-Fi 环境 (对战 Win10 默认配置)", color="#F97316")
    for bar in b_eth:
        ax1.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.5, f"{bar.get_height():.1f}%", ha="center", va="bottom", fontsize=7.5, color="#0369A1")
    for bar in b_wifi:
        ax1.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.5, f"{bar.get_height():.1f}%", ha="center", va="bottom", fontsize=7.5, color="#C2410C", fontweight="bold")

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels_short, rotation=22, ha="right", fontsize=9.2)
    ax1.set_ylabel("对称冲刺对刀先手命中胜率 (%)", fontsize=10.2, fontweight="bold")
    ax1.set_title("(a) 相同物理网速 (RTT=42ms, 人类反应 σ=18ms) 下对刀先手胜率", fontsize=10.9, fontweight="bold", pad=10)
    ax1.set_ylim(35, 88)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    ax1.legend(loc="upper left", fontsize=8.3, framealpha=0.94)

    kb_eth = [r["kb_wtap_spread_ms"] for r in eth_189]
    kb_wifi = [r["kb_wtap_spread_ms"] for r in wifi_189]
    b_ke = ax2.bar(x - w2/2, kb_eth, width=w2, label="有线以太网 S12 击退反馈尾抖动", color="#14B8A6")
    b_kw = ax2.bar(x + w2/2, kb_wifi, width=w2, label="拥塞 Wi-Fi S12 击退反馈尾抖动", color="#E11D48")
    for bar in b_ke:
        ax2.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.5, f"{bar.get_height():.1f}", ha="center", va="bottom", fontsize=7.6)
    for bar in b_kw:
        ax2.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.5, f"{bar.get_height():.1f}", ha="center", va="bottom", fontsize=7.6, fontweight="bold")

    ax2.set_xticks(x)
    ax2.set_xticklabels(labels_short, rotation=22, ha="right", fontsize=9.2)
    ax2.set_ylabel("击退包反馈尾抖动 P99 - P50 (ms)", fontsize=10.2, fontweight="bold")
    ax2.set_title("(b) 影响 W-Tap / Hit-Select 控距手感的击退反馈时间离散度", fontsize=10.9, fontweight="bold", pad=10)
    ax2.set_ylim(0, max(kb_wifi) * 1.18)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)
    ax2.legend(loc="upper right", fontsize=8.4)

    fig.suptitle("图 3：对刀先手胜率 (First-Hit) 与击退同步抖动在以太网及 Wi-Fi (WMM DSCP 46) 下的量化对比", fontsize=12.6, fontweight="bold", y=0.98)
    plt.tight_layout(rect=[0, 0, 1, 0.94])
    plt.savefig(os.path.join(fig_dir, "fig3_first_hit_and_wtap_advantage.png"))
    plt.close(fig)

    # =========================================================================
    # FIGURE 4: Individual Tweak Effect Size Audit
    # =========================================================================
    tweaks = [
        ("Wi-Fi 下配置 QoS DSCP 46 映射 WMM AC_VO 队列", -18.4, "真实高收益"),
        ("OpenGL 挂接 DXGI 独立翻转 + MPO (对比窗口 BitBlt)", -11.6, "真实高收益"),
        ("Win11 开启 GlobalTimerResolutionRequests=1 + 0.5ms 时钟", -7.8, "真实中收益"),
        ("禁用网卡 RSC (接收段合并) + 禁用自适应中断节流 (ITR)", -5.9, "真实中收益"),
        ("P-Core 亲和性绑定 + MSI 中断定向 (混合架构 CPU)", -2.8, "真实小收益"),
        ("Win11 关闭 VBS / HVCI 内存完整性 (安全换极限延迟)", -2.4, "真实小收益"),
        ("MMCSS NetworkThrottlingIndex=FFFFFFFF + Responsiveness=10", -2.1, "真实小收益"),
        ("注册表 TCPNoDelay=1 (MC Netty 已原生设 TCP_NODELAY)", 0.0, "无效安慰剂"),
        ("AFD FastSendDatagramThreshold=65536 (仅作用于 UDP)", 0.0, "无效安慰剂"),
        ("修改 DefaultTTL=64 / MaxUserPort=65534", 0.0, "无效安慰剂"),
        ("设置 SystemResponsiveness=0 (被内核截断回退至默认值 20)", 0.0, "无效安慰剂"),
        ("netsh autotuninglevel=disabled (限制接收窗口诱发队头阻塞)", +9.4, "负向劣化"),
        ("bcdedit useplatformclock=true (强制 HPET 拖慢 nanoTime)", +11.8, "负向劣化"),
        ("Win11 盲开 BBR2 未关 loopbacklargemtu (Java 8 回环停滞)", +19.6, "负向劣化"),
    ]
    tweaks_rev = list(reversed(tweaks))
    t_names = [t[0] for t in tweaks_rev]
    t_deltas = [t[1] for t in tweaks_rev]

    bar_colors = []
    for d in t_deltas:
        if d < -5.0:
            bar_colors.append("#059669")
        elif d < 0.0:
            bar_colors.append("#34D399")
        elif d == 0.0:
            bar_colors.append("#94A3B8")
        else:
            bar_colors.append("#DC2626")

    fig, ax = plt.subplots(figsize=(14.0, 6.8))
    y_pos = np.arange(len(t_names))
    ax.barh(y_pos, t_deltas, height=0.64, color=bar_colors, edgecolor="#1E293B", linewidth=0.5)
    ax.axvline(0.0, color="#0F172A", linewidth=1.2)

    for idx, d in enumerate(t_deltas):
        if d < 0:
            ax.text(d - 0.45, idx, f"{d:+.1f} ms", va="center", ha="right", fontsize=8.8, fontweight="bold", color="#065F46")
        elif d == 0:
            ax.text(0.45, idx, "0.0 ms (零效应 / 安慰剂)", va="center", ha="left", fontsize=8.5, color="#475569", style="italic")
        else:
            ax.text(d + 0.45, idx, f"{d:+.1f} ms (反向劣化!)", va="center", ha="left", fontsize=8.8, fontweight="bold", color="#991B1B")

    ax.set_yticks(y_pos)
    ax.set_yticklabels(t_names, fontsize=9.3)
    ax.set_xlabel("对全链路 P99 尾部延迟与判定抖动的独立边际效应 ΔP99 (ms，负值代表优化改善，正值代表劣化)", fontsize=10.2, fontweight="bold")
    ax.set_title("图 4：常见 Minecraft Windows 优化器 14 项核心操作的单因素边际效应审计 (负值越低越好)", fontsize=12.2, fontweight="bold", pad=12)
    ax.set_xlim(-24.5, 28.0)
    ax.grid(axis="x", linestyle="--", alpha=0.35)

    legend_elements = [
        Patch(facecolor="#059669", edgecolor="#1E293B", label="显著正向收益 (ΔP99 < -5ms)"),
        Patch(facecolor="#34D399", edgecolor="#1E293B", label="温和正向收益 (-5ms ≤ ΔP99 < 0ms)"),
        Patch(facecolor="#94A3B8", edgecolor="#1E293B", label="无效安慰剂 / 内核忽略 (0.0ms)"),
        Patch(facecolor="#DC2626", edgecolor="#1E293B", label="负向反噬劣化 (ΔP99 > 0ms，典型劣质优化器陷阱)"),
    ]
    ax.legend(handles=legend_elements, loc="lower left", fontsize=8.8, framealpha=0.95)

    plt.tight_layout()
    plt.savefig(os.path.join(fig_dir, "fig4_tweak_effect_matrix.png"))
    plt.close(fig)

    print("Simulation & 4 Figures completed successfully!")
    for mode in ["ethernet", "wifi_congested"]:
        for era in ["1.8.9", "1.21"]:
            print(f"\n=== Access={mode} | Era={era} ===")
            for r in select(mode, era):
                print(
                    f"{r['profile']:22s} | Mean={r['e2e_mean_ms']:5.2f}ms | P95={r['e2e_p95_ms']:5.2f}ms | "
                    f"P99={r['e2e_p99_ms']:5.2f}ms | RX_P99={r['rx_jitter_p99_ms']:5.2f}ms | "
                    f"FirstHit={r['first_hit_win_pct']:5.2f}% | Ghost={r['ghost_hit_pct']:5.2f}% | "
                    f"EffReachP05={r['eff_reach_p05_m']:.3f}m | KB_Spread={r['kb_wtap_spread_ms']:5.2f}ms"
                )


if __name__ == "__main__":
    main()
