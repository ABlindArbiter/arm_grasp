"""W6-3：解析 IK 统计 + 工作空间散点图。

运行：
    cd ~/arm-grasp && source .venv/bin/activate
    python sim/scripts/ik_stats.py

两套统计
--------
1. **任务有效 100 点**（P1 验收用）
   在占位 limit 内随机 q，但只保留：
   - TCP z >= 0（桌面以上）
   - tool 仰角 α ∈ [-90°, 0°]（朝下/朝外，不是朝内/朝上）
   - 不翻侧（腕点与目标同侧）
   - tool 水平分量与 TCP 径向同向（朝外）
   然后 fk_dh → (p, α, φ) → ik_analytic，回代 TCP + tool z。
   这是你实际会抓的区域。

2. **全关节空间 500 点**（应力测试，不进验收）
   不做任务过滤，包含 tool 朝内/朝上/翻侧/桌面以下。
   用来暴露 α/φ 的表示边界，不代表任务失败。

输出：
    docs/media/workspace.png（5000 个随机 q 正解扫出的 r-z + 3D）
"""
from __future__ import annotations

import math
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "pc"))

from arm.kinematics import (  # noqa: E402
    L4,
    LIMITS_DEG,
    _wrap,
    fk_dh,
    ik_analytic,
    tool_axis,
    within_placeholder_limits,
)

RNG = np.random.default_rng(0)


def random_dh_q():
    return np.array([math.radians(RNG.uniform(lo, hi)) for lo, hi in LIMITS_DEG])


def pose_from_q(q):
    T = fk_dh(q)
    return T[:3, 3].copy(), T[:3, :3].copy()


def task_valid(p_mm, R):
    """这个 q 是否落在“5D 抓取任务”的有效区域。"""
    if p_mm[2] < 0.0:
        return False

    alpha = math.asin(float(np.clip(R[2, 2], -1.0, 1.0)))
    if alpha < math.radians(-90.0) - 1e-9 or alpha > 1e-9:
        return False

    r = math.hypot(p_mm[0], p_mm[1])
    if r < 1e-9:
        return False
    q1 = math.atan2(p_mm[1], p_mm[0])
    a = tool_axis(alpha, q1)

    # tool 水平分量必须与 TCP 径向同向（朝外）
    if a[0] * p_mm[0] + a[1] * p_mm[1] <= 0.0:
        return False

    # 腕点必须在目标同侧（不翻侧）
    wx = p_mm[0] - L4 * a[0]
    wy = p_mm[1] - L4 * a[1]
    if math.hypot(wx, wy) < 1e-9:
        return False
    if math.cos(math.atan2(wy, wx) - q1) < 0.0:
        return False

    return True


def sample(n, task_only):
    """返回 (n, stats)。task_only=True 时只保留任务有效点。"""
    stats = dict(n=0, pos_ok=0, rot_ok=0, limit_ok=0, strict=0,
                 no_sol=0, pos_bad=0, no_limit=0, two_sol=0)
    tries = 0
    while stats["n"] < n and tries < 200000:
        tries += 1
        q0 = random_dh_q()
        p_mm, R = pose_from_q(q0)
        if task_only and not task_valid(p_mm, R):
            continue

        stats["n"] += 1
        alpha = math.asin(float(np.clip(R[2, 2], -1.0, 1.0)))
        phi = _wrap(q0[4] + q0[0])

        sols = ik_analytic(p_mm[0], p_mm[1], p_mm[2], alpha=alpha, phi=phi)
        if not sols:
            stats["no_sol"] += 1
            continue
        if len(sols) == 2:
            stats["two_sol"] += 1

        pos_good = rot_good = in_limit = False
        for s in sols:
            T = fk_dh(s["q"])
            p_hat = T[:3, 3]
            R_hat = T[:3, :3]
            if np.allclose(p_hat, p_mm, atol=1e-6) and np.allclose(R_hat[:, 2], R[:, 2], atol=1e-6):
                pos_good = True
            if np.allclose(R_hat, R, atol=1e-6):
                rot_good = True
            if within_placeholder_limits(s["q"]):
                in_limit = True

        stats["pos_ok"] += int(pos_good)
        stats["rot_ok"] += int(rot_good)
        stats["limit_ok"] += int(in_limit)
        stats["strict"] += int(pos_good and rot_good and in_limit)
        if not pos_good:
            stats["pos_bad"] += 1
        elif not in_limit:
            stats["no_limit"] += 1
    return stats


def print_stats(title, s):
    n = max(1, s["n"])
    print(f"\n=== {title}（{s['n']} 点）===")
    print(f"IK 有解：{s['n'] - s['no_sol']}/{s['n']}")
    print(f"TCP + tool z 回代：{s['pos_ok']}/{s['n']} = {100.0 * s['pos_ok'] / n:.1f}%")
    print(f"全姿态（含 φ）回代：{s['rot_ok']}/{s['n']} = {100.0 * s['rot_ok'] / n:.1f}%")
    print(f"占位 limit 内：{s['limit_ok']}/{s['n']} = {100.0 * s['limit_ok'] / n:.1f}%（真机 limit P2）")
    print(f"严格全过：{s['strict']}/{s['n']} = {100.0 * s['strict'] / n:.1f}%")
    print(f"无解：{s['no_sol']}；位置回代失败：{s['pos_bad']}；"
          f"有解但不在占位 limit：{s['no_limit']}；两肘解：{s['two_sol']}/{s['n']}")


def main():
    task = sample(100, task_only=True)
    stress = sample(500, task_only=False)
    print_stats("任务有效 100 点（P1 验收）", task)
    print_stats("全关节空间 500 点（应力测试）", stress)

    # ---- 工作空间散点（全空间，正解扫）----
    n_ws = 5000
    xs, ys, zs, rs, alphas = [], [], [], [], []
    for _ in range(n_ws):
        q = random_dh_q()
        p_mm, R = pose_from_q(q)
        xs.append(p_mm[0]); ys.append(p_mm[1]); zs.append(p_mm[2])
        rs.append(math.hypot(p_mm[0], p_mm[1]))
        alphas.append(math.degrees(math.asin(float(np.clip(R[2, 2], -1.0, 1.0)))))

    xs, ys, zs = np.array(xs), np.array(ys), np.array(zs)
    rs, alphas = np.array(rs), np.array(alphas)

    fig = plt.figure(figsize=(12, 5))
    ax1 = fig.add_subplot(1, 2, 1)
    sc = ax1.scatter(rs, zs, c=alphas, s=2, cmap="viridis", alpha=0.6)
    ax1.axhline(0.0, color="k", lw=0.8, ls="--", label="table z=0")
    ax1.set_xlabel("r = sqrt(x^2+y^2)  [mm]")
    ax1.set_ylabel("z  [mm]")
    ax1.set_title("workspace: r-z (color = tool alpha)")
    ax1.legend(loc="upper right")
    fig.colorbar(sc, ax=ax1, label="alpha [deg]")

    ax2 = fig.add_subplot(1, 2, 2, projection="3d")
    ax2.scatter(xs, ys, zs, c=alphas, s=2, cmap="viridis", alpha=0.5)
    ax2.set_xlabel("x [mm]"); ax2.set_ylabel("y [mm]"); ax2.set_zlabel("z [mm]")
    ax2.set_title("workspace: x-y-z")

    plt.tight_layout()
    out = os.path.join(REPO, "docs", "media", "workspace.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    plt.savefig(out, dpi=150)
    print(f"\nworkspace.png: {out}")
    print(f"r: {rs.min():.1f}..{rs.max():.1f} mm；z: {zs.min():.1f}..{zs.max():.1f} mm；"
          f"alpha: {alphas.min():.1f}..{alphas.max():.1f} deg")


if __name__ == "__main__":
    main()
