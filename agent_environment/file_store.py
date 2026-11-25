"""Removed in the checkpoint/workspace refactor.

The previous global workspace store was replaced by
:mod:`checkpoint_store.CheckpointStore`. There is no global workspace anymore:
checkpoints are persistent images and workspaces are ephemeral per-process
copies. This module only remains so an accidental legacy import fails clearly.
"""

raise ImportError(
    "file_store was removed; use checkpoint_store.CheckpointStore"
)
