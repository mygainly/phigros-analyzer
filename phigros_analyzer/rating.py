"""RKS / B19 计算。

官方 RKS 公式（B19 + φ）::

    RKS = (B19 之和 + 最高 φ 单曲 RKS) / 20

* B19：所有已游玩谱面中单曲 RKS 最高的 19 个
* φ：所有达成 100% 准确率（满分）的谱面中单曲 RKS 最高的一个；
  即使它已经在 B19 里，也会再计一次
* 单曲 RKS：``定数 × ((acc - 55) / 45)²``，acc < 70 时记 0

如果有效成绩不足 19 条，就按实际条数求和，分母仍然是 20。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .records import PlayEntry

MAX_B19 = 19


@dataclass
class B19Result:
    rks: float = 0.0
    best19: list[PlayEntry] = field(default_factory=list)
    best_phi: PlayEntry | None = None
    cutoff: float = 0.0   # 第 19 名的单曲 RKS；不足 19 条时为 0

    @property
    def phi_rks(self) -> float:
        return self.best_phi.rks if self.best_phi else 0.0

    @property
    def best19_sum(self) -> float:
        return sum(e.rks for e in self.best19)


def compute_b19(entries: list[PlayEntry]) -> B19Result:
    """按官方规则计算 RKS 与 B19。定数未知（不在曲库）或 acc < 70 的成绩不计入。"""
    rated = [e for e in entries if e.constant is not None and e.acc >= 70.0]
    rated.sort(key=lambda e: (-e.rks, -(e.constant or 0), e.title))
    best19 = rated[:MAX_B19]
    phi_entries = [e for e in rated if e.is_phi]
    best_phi = max(phi_entries, key=lambda e: (e.rks, e.constant or 0), default=None)
    total = sum(e.rks for e in best19) + (best_phi.rks if best_phi else 0.0)
    rks = total / 20.0
    cutoff = best19[-1].rks if len(best19) >= MAX_B19 else 0.0
    return B19Result(rks=rks, best19=best19, best_phi=best_phi, cutoff=cutoff)


def expected_accuracy(constant: float, rks: float) -> float:
    """在某定数谱面上打出与当前 RKS 等值的单曲 RKS 需要的准确率（%）。"""
    if not constant or constant <= 0:
        return 100.0
    if rks >= constant:
        return 100.0
    eff = max(0.0, rks / constant)
    acc = 55.0 + 45.0 * (eff ** 0.5)
    return min(100.0, acc)


def accuracy_for_eff(eff: float) -> float:
    """达成率 → 准确率（%）。eff < 0 视为 0。"""
    eff = max(0.0, min(1.0, eff))
    return min(100.0, 55.0 + 45.0 * (eff ** 0.5))
