# Whole-unit native fixture regeneration

The fixture checker reruns every LP64 published suite with CBMC 6.11.0 and MiniSat under the
whole-unit GCC preprocessor and confined job runner:

```bash
python3 t/native_fixture_check.py --cbmc "$CBMC" --out NEW_DIR \
  --timeout 1500 --memory-limit-mb 4096 --solver minisat2 \
  --case flac-metaflac-parse-uint32 --case libcoap-opt-parse-delta \
  --case libevent-servname-port-range --case libuv-utf8-decode1 \
  --case msgpack-c-print-buffer-empty-bin --case open62541-datetime-parse-year
```

All six LP64 suites pass, covering 21 rows. FLAC, libevent and msgpack receive checker-only bodies
for the library symbols their models supply, while their native units link the C library. Their
unit hashes move; libcoap, libuv and open62541 do not move. The msgpack property count rises by 42
because CBMC checks its unit-defined variadic `snprintf` body. The libevent original confirms one
witness again because replay calls the C library's `strtol`.

This host has no 32-bit sanitizer runtime. The betaflight and inav unit hashes already match the
final preprocessor, while their seven verdict rows retain the preceding suite measurements and say
so in `provenance`. Their real suites, and the unpublished px4 suite, stop at the named case-ABI
readiness refusal. The evidence therefore records 29 active baseline rows, six rerun suites and
three unavailable ILP32 fixtures without turning an unavailable runtime into a verdict.

The resource fields name their measurement scopes. `peak_service_cgroup_memory_mb` and
`service_cgroup_cpu_seconds` come from the service cgroup containing the workload;
`payload_wall_seconds` surrounds payload execution inside the service; `gate_wall_seconds` also
includes launch and artifact publication work in the grader.
