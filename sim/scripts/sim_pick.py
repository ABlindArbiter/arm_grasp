"""W6-2：目标 → 库 IK（URDF q）→ 梯形轨迹 → PyBullet，画 TCP 轨迹。

运行（无界面，先验证）：
    cd ~/arm-grasp && source .venv/bin/activate
    python sim/scripts/sim_pick.py

运行（录 20s 视频，需要桌面/GUI）：
    python sim/scripts/sim_pick.py --gui --video docs/media/w6_demo.mp4 --seconds 20

为什么用库 IK
-------------
解析 IK 的 q 是 DH 角；URDF 的 q 是另一套零位（theta_offset 还没标定，P2-W7 才做）。
P1 仿真先用 PyBullet 库 IK 拿到 URDF q，避免“IK 算对、臂装反”。
解析 IK 的 q 只用于 DH 统计（W6-3），不直接喂 URDF。

注意
----
- 这里用 resetJointState 做运动学播放，绕过 URDF 的占位 limit（0..range）。
  P2 真机会用位置控制 + 软限位，不能这样绕过。
- 视频用 PyBullet 的 STATE_LOGGING_VIDEO_MP4；需要 GUI 上下文。
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time

import numpy as np
import pybullet as p
from scipy.spatial.transform import Rotation

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "pc"))

from arm.kinematics import fk_dh, ik_analytic  # noqa: E402
from arm.trajectory import joint_trajectory  # noqa: E402

URDF = os.path.join(REPO, "sim", "urdf", "arm5.urdf")

TARGET = (0.10, 0.0, 0.03)         # m（离桌面留 30mm，避免库 IK 误差把 TCP 压到桌面下）
ALPHA = -math.pi / 2               # tool 垂直向下
PHI = 0.0

VMAX = 0.6                         # rad/s（演示用，保守）
AMAX = 1.2                         # rad/s^2
DT = 1.0 / 240.0


def lib_ik(robot, target_p, target_R):
    """PyBullet 库 IK：位置 + 姿态，返回 URDF q[:5]。"""
    quat = Rotation.from_matrix(target_R).as_quat()
    ik = p.calculateInverseKinematics(
        robot, 6, target_p,
        targetOrientation=quat,
        lowerLimits=[-math.pi] * 6,
        upperLimits=[math.pi] * 6,
        jointRanges=[2 * math.pi] * 6,
        restPoses=[0.0] * 6,
        maxNumIterations=300,
        residualThreshold=1e-8,
    )
    return np.array(ik[:5])


def build_trajectory(q0, q1):
    """每个关节一条梯形曲线，取最大 T，插值到公共时间轴。"""
    prof = [joint_trajectory(q0[i], q1[i], VMAX, AMAX, DT) for i in range(5)]
    T_total = max(x[0][-1] for x in prof)
    t_common = np.arange(0.0, T_total + DT, DT)
    q_cmd = np.array([np.interp(t_common, x[0], x[1]) for x in prof])
    return t_common, q_cmd, T_total


def add_target_markers(target):
    x, y, z = target
    d = 0.01
    p.addUserDebugLine([x - d, y, z], [x + d, y, z], [0, 1, 0], 2, 0)
    p.addUserDebugLine([x, y - d, z], [x, y + d, z], [0, 1, 0], 2, 0)
    p.addUserDebugLine([x, y, z - d], [x, y, z + d], [0, 1, 0], 2, 0)


def add_table_grid():
    # 桌面 z=0 的参考网格
    for i in range(-4, 5):
        v = i * 0.05
        p.addUserDebugLine([v, -0.2, 0], [v, 0.2, 0], [0.5, 0.5, 0.5], 1, 0)
        p.addUserDebugLine([-0.2, v, 0], [0.2, v, 0], [0.5, 0.5, 0.5], 1, 0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gui", action="store_true", help="打开 PyBullet GUI（录视频必须）")
    parser.add_argument("--video", default=None, help="mp4 输出路径")
    parser.add_argument("--seconds", type=float, default=20.0, help="视频时长，默认 20s")
    args = parser.parse_args()

    if args.video and not args.gui:
        print("警告：--video 需要 GUI 上下文；请加 --gui，否则可能录不出来。")

    p.connect(p.GUI if args.gui else p.DIRECT)
    p.setGravity(0, 0, -9.81)
    p.setTimeStep(DT)

    robot = p.loadURDF(URDF, useFixedBase=True)

    # 解析解 → 目标位姿（给库 IK 当 targetOrientation）
    sols = ik_analytic(TARGET[0] * 1000.0, TARGET[1] * 1000.0, TARGET[2] * 1000.0,
                       alpha=ALPHA, phi=PHI)
    q_ana = sols[0]["q"]
    T = fk_dh(q_ana)
    target_p = T[:3, 3] / 1000.0
    target_R = T[:3, :3].copy()

    q_goal = lib_ik(robot, target_p, target_R)
    q_start = np.zeros(5)

    t_common, q_cmd, T_total = build_trajectory(q_start, q_goal)
    print(f"target = {TARGET} m, alpha = {math.degrees(ALPHA):.1f}°, phi = {math.degrees(PHI):.1f}°")
    print(f"q_start = {np.round(q_start, 3)}")
    print(f"q_goal  = {np.round(q_goal, 3)}")
    print(f"T_total = {T_total:.2f}s, samples = {len(t_common)}")

    add_target_markers(TARGET)
    add_table_grid()

    log_id = None
    if args.video:
        os.makedirs(os.path.dirname(os.path.abspath(args.video)), exist_ok=True)
        log_id = p.startStateLogging(p.STATE_LOGGING_VIDEO_MP4, args.video)

    # 循环播放，凑够 --seconds
    loops = max(1, int(math.ceil(args.seconds / max(T_total, 1e-6))))
    prev_tcp = None
    min_tcp_z = 1e9
    for _ in range(loops):
        for k in range(len(t_common)):
            for i in range(5):
                p.resetJointState(robot, i, float(q_cmd[i, k]))
            p.stepSimulation()

            tcp = p.getLinkState(robot, 6)[4]
            min_tcp_z = min(min_tcp_z, tcp[2])
            if prev_tcp is not None:
                p.addUserDebugLine(prev_tcp, tcp, [1, 0, 0], 2, 0)
            prev_tcp = tcp

            if args.gui:
                time.sleep(DT)

    if log_id is not None:
        p.stopStateLogging(log_id)

    # 最终 TCP
    for i in range(5):
        p.resetJointState(robot, i, float(q_goal[i]))
    p.stepSimulation()
    tcp_final = p.getLinkState(robot, 6)[4]
    err_mm = float(np.linalg.norm(np.array(tcp_final) - np.array(target_p)) * 1000.0)
    max_speed = float(np.max(np.abs(np.diff(q_cmd, axis=1))) / DT)

    print(f"final TCP = {np.round(tcp_final, 4)} m")
    print(f"final error vs target_p = {err_mm:.2f} mm")
    print(f"min TCP z = {min_tcp_z:.4f} m（>=0 表示没穿桌面）")
    print(f"max joint speed = {max_speed:.3f} rad/s（VMAX={VMAX}）")
    if args.video:
        print(f"video: {args.video}")

    p.disconnect()


if __name__ == "__main__":
    main()
