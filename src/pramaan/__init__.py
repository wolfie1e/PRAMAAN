"""PRAMAAN - proof-carrying safety and invariant verification for autonomous financial voice agents.

"Pramaan" (Sanskrit: proof, valid evidence). Every safety decision emitted by this system carries a
machine-checkable certificate naming the obligations it discharged and the evidence it relied on;
an independent checker re-derives those obligations before a decision is trusted.
"""

__all__ = ["KERNEL_VERSION", "__version__"]

__version__ = "1.0.0"
# Bumped whenever decision semantics change; stamped into every decision and certificate so that
# historical replays can detect kernel drift.
KERNEL_VERSION = "pramaan-kernel/1.0.0"
