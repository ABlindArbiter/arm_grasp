"""W6-4：无 GUI 逐帧渲染 20s 演示视频（MP4）。

为什么不用 --gui：
    当前环境没有显示上下文，PyBullet 的 STATE_LOGGING_VIDEO_MP4 依赖 GUI。
    这里用 DIRECT + getCameraImage 逐帧渲染，再用 imageio-ffmpeg 编码。

运行：
    cd ~/arm-grasp && source .venv/bin/activate
    python sim/scripts/record_demo.py                 # 20s
    python sim/scripts/record_demo.py --seconds 2     # 快速试渲染

输出：
    docs/media/w6_demo.mp4
"""
from __future__ import annotations

import argparse
import math
import os
import sys

import imageio
import numpy as np
import pybullet as p

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "sim", "scripts"))

import sim_pick as sp  # noqa: E402


def make_visual_box(half, pos, rgba):
    vs = p.createVisualShape(p.GEOM_BOX, halfExtents=half, rgbaColor=rgba)
    return p.createMultiBody(0, -1, vs, basePosition=pos)


def make_visual_sphere(radius, pos, rgba):
    vs = p.createVisualShape(p.GEOM_SPHERE, radius=radius, rgbaColor=rgba)
    return p.createMultiBody(0, -1, vs, basePosition=pos)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--out", default=os.path.join(REPO, "docs", "media", "w6_demo.mp4"))
    args = parser.parse_args()

    p.connect(p.DIRECT)
    p.setGravity(0, 0, -9.81)
    p.setTimeStep(sp.DT)
    robot = p.loadURDF(sp.URDF, useFixedBase=True)

    # 目标位姿：解析解 -> 库 IK 拿 URDF q
    sols = sp.ik_analytic(sp.TARGET[0] * 1000.0, sp.TARGET[1] * 1000.0, sp.TARGET[2] * 1000.0,
                          alpha=sp.ALPHA, phi=sp.PHI)
    q_ana = sols[0]["q"]
    T = sp.fk_dh(q_ana)
    target_p = T[:3, 3] / 1000.0
    target_R = T[:3, :3].copy()
    q_goal = sp.lib_ik(robot, target_p, target_R)
    q_start = np.zeros(5)

    t_common, q_cmd, T_total = sp.build_trajectory(q_start, q_goal)

    # 桌面 + 目标球 + TCP 轨迹小球
    make_visual_box([0.25, 0.25, 0.004], [0, 0, -0.004], [0.78, 0.78, 0.78, 1])
    make_visual_sphere(0.008, target_p, [0.1, 0.9, 0.1, 1])

    trail = []
    for k in range(0, len(t_common), 25):
        for i in range(5):
            p.resetJointState(robot, i, float(q_cmd[i, k]))
        p.stepSimulation()
        trail.append(p.getLinkState(robot, 6)[4])
    for pos in trail:
        make_visual_sphere(0.0022, pos, [0.95, 0.15, 0.15, 1])

    view = p.computeViewMatrixFromYawPitchRoll(
        cameraTargetPosition=[0.06, 0.0, 0.09],
        distance=0.55, yaw=45, pitch=-22, roll=0, upAxisIndex=2,
    )
    proj = p.computeProjectionMatrixFOV(
        fov=55, aspect=960 / 720, nearVal=0.01, farVal=2.0,
    )

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    writer = imageio.get_writer(args.out, fps=args.fps, codec="libx264", quality=8,
                                macro_block_size=16)
    n_frames = int(args.seconds * args.fps)
    for f in range(n_frames):
        tt = (f / args.fps) % max(T_total, 1e-6)
        for i in range(5):
            p.resetJointState(robot, i, float(np.interp(tt, t_common, q_cmd[i])))
        p.stepSimulation()
        img = p.getCameraImage(
            960, 720, view, proj,
            renderer=p.ER_TINY_RENDERER,
            lightDirection=[1, 1, 1],
        )
        rgb = np.reshape(img[2], (img[1], img[0], 4))[:, :, :3].astype(np.uint8)
        writer.append_data(rgb)
        if (f + 1) % 60 == 0:
            print(f"  {f + 1}/{n_frames} frames")

    writer.close()
    p.disconnect()
    size_mb = os.path.getsize(args.out) / (1024 * 1024)
    print(f"video: {args.out}  ({args.seconds:.0f}s, {n_frames} frames, {size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
