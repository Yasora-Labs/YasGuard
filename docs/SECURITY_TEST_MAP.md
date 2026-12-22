# Security and stress test map

YasGuard is an **advisory, cooperative** ledger. It is not an OS sandbox, does not stop an agent from writing
files, and receipts/events carry checksums that detect accidental or casual edits but are **not tamper-proof**
(anyone with write access to the SQLite file can rewrite history and recompute checksums). Owner labels are unauthenticated.

| Concern | Reproducible test(s) |
|---|---|
| Concurrent claims | `test_agentguard.py::test_atomic_concurrent_claims`, `test_concurrent_multiprocess_claim_and_reclaim_contention`, `test_stress.py::test_many_agents_contending_on_overlapping_scopes` (24 processes) |
| Conflicting writers / overlap | `test_parent_child_conflict`, `test_case_alias_conflict`, `test_duplicate_active_and_completed`, dogfood overlap step |
| Races (reclaim) | multiprocess reclaim test, `test_stress.py::test_agent_crash_then_single_rescuer_wins_and_old_token_fenced` |
| Expired leases | `test_no_auto_release_without_lease_expiry`, `test_reclaim_before_expiry_denied`, `test_status_table_flags_stale_leases` |
| Fencing validation | `test_crash_recovery_stale_reclaim_and_fencing_token_rejection`, zombie heartbeat in stress test, dogfood |
| Crash + recovery | stress crash test, `scripts/dogfood.py`, `test_integrity.py::test_backup_restore_roundtrip_keeps_fencing_continuity` |
| Unauthorized scope modification | `test_audit_*` (working tree, staged, untracked, committed diff), dogfood out-of-scope write |
| Symlinks / path traversal | `test_audit_working_tree_symlink_edges`, `test_symlink_escape_and_rename_edge_cases_across_worktree`, `test_invalid_scopes`, `test_nonportable_paths_denied` |
| Rename / case-insensitive FS | `test_audit_renames_*`, `test_copy_and_worktree_rename_both_paths`, `test_case_alias_conflict`, `test_audit_case_insensitive_path`, `test_cross_platform_path_normalization_and_case_collisions` (run on macOS APFS, Windows NTFS, Linux in CI) |
| DB integrity (corruption / partial write) | `test_integrity.py` (garbage file, truncated file, rollback of partial claim, `check`), `test_append_only_events_rejects_update_and_delete`, `test_schema_migration_from_legacy_db` |
| Evidence validation | `test_test_receipt_checksum_and_tamper_detection`, `test_wrong_owner_and_empty_evidence` |
| Multi-agent stress | `test_stress.py`, `scripts/dogfood.py`, `scripts/upgrade_check.py` |
| MCP surface | `test_mcp.py` (protocol, overlap denial, fail-closed on bad args) |

Known limits: no authentication of owners; the DB file is not encrypted or signed; single host only
(SQLite file locking over network filesystems is unsupported); audits observe Git state, they do not prevent writes.
