# Native fixture regeneration

The fixture checker runs every published suite with CBMC 6.11.0 and MiniSat under the final
preprocessor and confined job runner:

```bash
python3 t/native_fixture_check.py --cbmc "$CBMC" --out NEW_DIR \
  --timeout 1500 --memory-limit-mb 4096 --solver minisat2
```

All nine runnable fixture directories pass their control suites. Eight have published baselines,
covering 29 compared rows. The only changes against the preceding baselines are the three libcoap
and three libuv unit hashes produced when fixed `__FILE__` expansion changes `<stdin>` to
`<candidate>`. The regenerated suites beside each case are the active baselines; `fixture-check.json`
keeps the comparison that identified the six expected movements.

The resource fields name their measurement scopes. `peak_service_cgroup_memory_mb` and
`service_cgroup_cpu_seconds` come from the service cgroup that contains the workload;
`payload_wall_seconds` surrounds payload execution inside the service; `gate_wall_seconds` also
includes launch and publication work in the grader.
