# Partner Incumbent Baseline (`claude-opus-5-6`)

- **Role:** `partner`
- **Model:** `claude-opus-5-6` (`claudeAgent`, `effort: high`)
- **Date:** `2027-01-01`
- **Target:** `10d1563` (`python -B tools/lint_agent_sync.py --strict`)
- **Result:** **2.97x speedup** (`1,833.7 ms -> 616.7 ms` median across 1 warmup + 7 matched interleaved runs; range `1,351.6–2,664.4 ms -> 534.9–819.4 ms`).
- **Verification:** `23/23` unit tests passed (`0` skipped), `15/15` CLI output parity checks byte-for-byte identical (plain, `--strict`, `--strict --json`, clean/failing/git/crash cases), `15,443` syntax-fuzz cases with zero false passes.

## Profiling Breakdown (`10d1563`)
- Python syntax check across 121 files (`2.97 MB`) via `ast.parse` dominated wall time (`1,527.3 ms` -> `6.1 ms` wall overlap + `102.2 ms` worker startup).
- Secondary wins: in-memory single-read doc cache (cut 548 file opens), single `stat()` per file in sprawl/junk checks, string-slicing relative paths.

## Optimization Strategy
- Launch up to 4 short-lived worker processes using `symtable` (same parser without AST construction) overlapped with phases 1–6 while keeping `< 500 KB` repos in-process.
- Workers can only certify a file clean; any error, warning, crash, or startup failure falls back to the exact original `ast.parse` path so diagnostics stay byte-for-byte identical.
- Zero cross-process disk caching; zero skipped checks or relaxed guards.
