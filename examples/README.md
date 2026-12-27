# Example certificates

Two certificates to replay with `dawnr check`, which needs no model and no key:

```bash
dawnr check examples/larger.cert.json
dawnr check examples/clamp.cert.json
```

| File | How it was made |
|---|---|
| `larger.cert.json` | `dawnr ask "Return the larger of two integers."` with three tests, as the README shows. Command A (`command-a-03-2025`) wrote the program and the Python through Cohere's API on 2026-12-16, at commit `531be41c`. |
| `clamp.cert.json` | The `prove` tool of `dawnr mcp`, given the program in `clamp.t`, three tests and an independent Python solution, all written by hand. No model was involved. Same day and commit. |

Dafny, F*, Lean and SPARK proved both programs where they were made, and each program's sabotaged twin was refuted.
`dawnr check` runs the provers installed where you replay it; a prover the certificate names and your machine lacks
is reported as not checked, never counted.

A certificate is an [in-toto](https://github.com/in-toto/attestation) statement: each part is named with its SHA-256,
so a certificate whose program was edited fails before any prover runs. [t/certificate.py](../t/certificate.py) lists
everything `dawnr check` does again.
