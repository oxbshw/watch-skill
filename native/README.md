# watch-skill-native

Optional Rust accelerators for [Watch Skill](../README.md). The engine never
requires them: every function has a pure-Python twin in
`src/watch_skill/native.py`, and the test suite holds both to the same answers.

```bash
pip install "watch-skill[native]"   # once wheels are published
WATCHSKILL_NATIVE=0 watch-skill ... # force the Python path
```

| Function | What it speeds up | Measured (100k × 384-dim vectors, Windows, 2026-12-08) |
| --- | --- | --- |
| `cosine_scores` | semantic search over the index: each blob scored in place at its own width (float16 or float32), in parallel, GIL released | float32 232.7 → 58.7 ms (4.0×) · float16 314.4 → 78.0 ms (4.0×) · mixed widths 361.5 → 68.6 ms (5.3×) |
| `hamming_many` | frame-hash distances for dedup and recording alignment | — |

## Building from a checkout

```bash
cd native
cargo test --no-default-features --lib          # the Rust unit tests
uvx --from "maturin>=1.9,<2" maturin build --release --out dist
uv pip install dist/*.whl                        # into the engine's environment
```

On Windows without the MSVC build tools, the GNU toolchain works:

```bash
rustup toolchain install stable-x86_64-pc-windows-gnu --profile minimal
RUSTUP_TOOLCHAIN=stable-x86_64-pc-windows-gnu \
  uvx --from "maturin>=1.9,<2" maturin build --release --target x86_64-pc-windows-gnu --out dist
```

The wheel targets the stable ABI (`abi3`, CPython ≥ 3.11), so one wheel per
platform serves every Python the engine supports.
