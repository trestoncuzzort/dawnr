# Whole-unit native fixture regeneration

The fixture checker reruns every published suite with CBMC 6.11.0 and MiniSat under the
whole-unit GCC preprocessor and confined job runner:

```bash
python3 t/native_fixture_check.py --cbmc "$CBMC" --out NEW_DIR \
  --timeout 1500 --memory-limit-mb 4096 --solver minisat2
```

All twelve fixture suites pass and the evidence records 44 active baseline rows: 33 rows from the nine
LP64 suites and 11 rows from Betaflight, INAV and PX4 under ILP32. For cronie, libfuse and nvme the
suite-whole-unit file is the latest published suite; their suite-2026-12-21 files are kept beside it. Every row binds both the checker
unit and the native preprocessed unit. FLAC, libevent and msgpack receive checker-only bodies for the
library symbols their models supply, while their native units link the C library. The msgpack model
reads the default-promoted variadic integer types; its exhaustive native cross-check covers 19,506
stand-in comparisons and the full 422,720,025-input case domain without a fixed-source failure.
The libevent original confirms one witness because replay calls the C library's `strtol`.

The resource fields name their measurement scopes. `peak_service_cgroup_memory_mb` and
`service_cgroup_cpu_seconds` come from the service cgroup containing the workload;
`payload_wall_seconds` surrounds payload execution inside the service; `gate_wall_seconds` also
includes launch and artifact publication work in the grader.
