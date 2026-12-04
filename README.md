# Defects4J instrumenter (efl-dataset-v3)

Produces one ordered-trace dataset per Defects4J bug for fault localization: every test of the selected test
classes, its status, its sequence of executed line points, and the ground-truth fault locations. Output format:
[DATASET_FORMAT_README.md](DATASET_FORMAT_README.md) (efl-dataset-v3 only).

## Use

Requirements: Linux, JDK 11 (`/usr/lib/jvm/java-11-openjdk-amd64` is found automatically), `zstd`, git, svn, perl,
cpanm, curl, unzip. Defects4J 3.0.1 is extracted and initialised once from `defects4j-3.0.1.zip`.

```bash
python3 -m defects4j_efl_instrumenter prepare --defects4j defects4j-3.0.1.zip --work W
python3 -m defects4j_efl_instrumenter list --defects4j W/framework-cache/defects4j-3.0.1-*/framework/bin/defects4j --profile d4j-v1.2
python3 -m defects4j_efl_instrumenter instrument --defects4j .../framework/bin/defects4j --work W \
    --profile d4j-v1.2 --jobs 4            # or --projects Lang --bugs 1,9
python3 defects4j_efl_instrumenter/dataset_v3.py W/results/defects4j/Lang/v1/relevant   # validate
python3 -m unittest discover -s tests     # unit tests (the Java ones need JDK 11, zstd and the zip)
```

Results: `W/results/defects4j/<Project>/v<bug>/<selection>/`. Per-bug run log with timings and every test's
exception: `W/logs/<Project>-<bug>.<selection>.json`. Failed bugs: `W/instrumentation_failures.txt`. A finished
dataset whose manifest matches the code hash and options is reused (`--cache refresh` to redo).

Options: `--test-selection relevant` (default; Defects4J `tests.relevant` plus trigger classes) | `all` | `trigger`
(the classes that contain a trigger test); `--instrument-scope relevant` (default; `classes.relevant` plus
`classes.modified`) | `modified` | `all`; `--test-timeout` seconds per test (300); `--event-cap` events per test
(0 = lossless, default); `--byte-limit-gb` compressed raw trace bytes per bug (4); `--min-free-gb` (10);
`--max-heap` (4g); `--jobs` bugs in parallel (each bug runs one JVM at a time).

## Population

`--profile d4j-v1.2` (alias `scd4fl-2024`) is the Defects4J v1.2 population used by TriCoCo (TSE 2024) and EVANS
(ASE 2025): Chart 1-26, Closure 1-133, Lang 1-65, Math 1-106, Mockito 1-38, Time 1-27 (395 bugs). Defects4J 3.0.1
deprecates 7 of them, so **388** are usable: Closure-63 and Closure-93 (duplicates), Lang-2 and Time-21 (not
reproducible on Java 8), Lang-18, Lang-25, Lang-48 (not reproducible on Java 11). `list --profile d4j-v1.2` prints
both lists; `--include-deprecated` tries them anyway. All other projects work the same way, without manual labels.

## What a run does

1. `defects4j checkout` (buggy version only) and `defects4j compile`. Every selected test class must have a class file; `defects4j export -p cp.test` runs the
   compile target again, which in Mockito 12-38 (Ant `build.xml`) deletes the compiled tests, so the bug is
   recompiled once when a test class is missing and fails if one is still missing.
2. **Points.** `ClassScanner` reads the class files of the instrumented classes and creates one point per
   (class, method, descriptor, source line) that has a line-number entry; ids 1..N in sorted order. Compiler
   generated accessor and bridge methods are skipped (their line numbers point at the class header); lambda bodies
   are kept. Granularity `bytecode_line_entry`: a probe fires when execution reaches a line-number entry; two
   consecutive entries of the same line in one method fire once.
3. **Ground truth** (`fault.json`, before any test runs; nothing about execution is used):
   - Locations come from the Defects4J minimised patch (`framework/projects/<P>/patches/<bug>.src.patch`):
     each maximal run of changed lines is one location (`replacement`, or `deletion` when the fix only removes
     buggy code). Every changed line is checked against the checkout text; a line that differs makes its location
     `unavailable` (`line_mismatch`) - lines are never shifted.
   - Omissions (the fix only adds code) use the manually labelled candidate lines of
     [fault-localization-data](https://bitbucket.org/rjust/fault-localization-data) (Pearson et al., ICSE 2017),
     vendored in `defects4j_efl_instrumenter/labels/` with provenance and licence notes. One location per
     labelled omission. Without candidates the location is `unavailable` (`no_candidate_lines`); for projects
     outside the 395 bugs every omission is `unavailable` (`unlabelled_insertion`).
   - Labels are compared with the patch and checkout; every disagreement is listed in `label_mismatches`.
   - Line -> point mapping, recorded per line: `exact` (points on the line); `statement` (points of the innermost
     statement, loop/if/switch header or field initialiser containing the line, from a javac parse; code of
     anonymous classes and lambdas inside it excluded); `method_entry` (a signature line maps to the first point of
     that method); `block_entry` (a line that only opens a block or a switch case, `} else {`, `try {`,
     `case X:`: the first statement inside it, same method, checked by brace balance); `fld_candidate` (a changed line without code, e.g. a closing brace or a field declaration, uses
     the labelled candidates of that line when there are any); otherwise `unmapped` with a reason
     (`no_code`, `declaration_without_code`, `compile_time_constant_or_no_bytecode`, `class_not_instrumented`).
     No nearest-line guess, never across methods.
   - Bug status: `ok` (all locations with code mapped), `partial`, `unavailable` (then `cc` = -1 for every test).
4. **Oracle run.** Every selected test class runs in its own JVM without the agent (`TestRunner`, JUnit 4
   `Request.aClass`, which handles JUnit 3, JUnit 4, `suite()`, `@Ignore`, parameterised runners). Status per test:
   `F` assertion or exception, `S` skipped (`@Ignore`, failed assumption), `U` timeout, JVM exit, class setup
   failure, `initializationError`/no tests, or an infrastructure error (linkage errors, `OutOfMemoryError`) unless
   the test is an official trigger. Test order is JUnit's order within the class; classes in sorted order.
5. **Traced run.** The same classes again, each in its own JVM with the agent (`-javaagent` only on that JVM, never
   on Ant or Defects4J). A JUnit run listener opens and closes a trace window per test; parameterised cases are
   separate tests (`Class::method[i]`).
6. **Inclusion.** A test is included if its status is T or F, the traced run gave the same status, and the trace is
   complete. Excluded rows stay in `tests.tsv` with a reason: `not_trigger_failure` (fails but is not in
   `tests.trigger`), `trigger_passes`, `trace_status_mismatch`, `timeout`, `trace_cap`, ... Tests that execute no
   instrumented code stay included with an empty trace. The failing set, the trigger set and every mismatch are in
   `manifest.oracle`.
7. **CC** (TriCoCo definition): an included passing test that executes at least one point of at least one fault
   location. `tests.tsv` column `locations` keeps the per-location flags for stricter definitions.
8. `dataset_v3.write_dataset` streams the traces into the v3 files and the reader validates small datasets
   completely before the directory is renamed into place.

## Execution details

- One JVM per test class: `java -Xmx4g -XX:+UseSerialGC -Djava.awt.headless=true -Duser.language=en
  -Duser.country=US -Dfile.encoding=UTF-8 -cp <defects4j cp.test>:<agent jar> TestRunner`, working directory = the
  checkout, `TZ=America/Los_Angeles` (as Defects4J). Test output is discarded.
- A watchdog kills the whole process group when one test runs longer than `--test-timeout`; that test gets `U`
  (`timeout`), a JVM that exits inside a test gives `U` (`jvm_exit`), and the remaining tests of the class run in a
  new JVM (their static state then starts fresh; `manifest.execution.jvms` counts JVMs).
- **Static state.** Class initialisers run once per JVM. While a `<clinit>` of an instrumented class runs, its
  events are recorded. When a later test first executes a point of that class, the recorded events are inserted at
  that position, so every test that uses the class has the initialiser in its trace, as in a fresh JVM
  (`manifest.execution.replayed_initialiser_events`). Approximations: the insertion point is the first executed
  point of the class rather than the exact first use; classes that are only used through constants or a subclass
  are not replayed; initialisers of non-instrumented classes and other static state (caches, singletons) are not
  reset. Events outside any test window (test class constructors of JUnit 3 suites, `@BeforeClass`, runner set-up)
  are not part of any trace; they are counted in `manifest.execution.events_outside_tests`, and fault points hit
  there are listed in `fault_points_executed_outside_tests`. Use `scripts/compare_isolated.py` to compare with one
  JVM per test.
- Tracing: the agent rewrites only the selected classes, keeps the class files' stack map frames (no class is
  loaded by the transformer). Events go to 1 MiB buffers, a writer thread compresses them (gzip level 1) into one
  file per JVM with an index of per-test segments (length, SHA-256, truncation flag) and per-test coverage
  bitmaps. RAM is constant. Default: lossless. `--event-cap N` stops writing a test's trace after N events
  (`truncated`, the test is excluded with `trace_cap`); the per-bug byte limit is the disk guard (`disk_guard`).
- Any agent initialisation error aborts the JVM; an instrumentation failure fails the bug.

## Changes against the previous version (audit findings D1-D12 in reports/instrumenter_audit.md)

Ant/Defects4J no longer run tests (D1, D7, D8), statuses come from a whole-class run compared with
`tests.trigger` (D3), ground truth is patch + manual omission candidates with statement mapping (D2, D4), skipped
tests and run counts come from JUnit (D5), timeouts kill the process group (D6), traces are streamed with an
optional cap (D9), empty traces stay (D10), parameterised cases are separate tests (D11); `validate_fixed`,
the fixed checkout, `--tests`, the external-ASM/Java 8 mode and the v2 outputs were removed, every source directory
is used for the source map, the cache key is the code hash plus options (D12).

## Known limits

- Traces are lossless by default. A few bugs are enormous: Math-16 (`relevant` = 263 test classes including
  `FastMathTest`) has 12.1 billion events, longest test 2.38 billion; the dataset is 92 MB on disk but about 24 GB
  as u16 ids in memory. Math-15, Math-59 and Math-3 have similar test sets. Use `--event-cap` (those tests are then
  excluded with `trace_cap`) or a streaming consumer.
- Whole-class execution differs from one JVM per test: on 168 compared tests no status differed, but 95 traces
  lacked points of lazily initialised caches or static state that an earlier test of the same JVM had set up, and
  in 1 test (Lang-9 `FastDateFormatTest::testCheckDefaults`) this changed whether a fault location was executed.
- Some tests are not deterministic (random data, threads, time): event counts of Math-19 and Mockito-1 differed
  slightly between runs; statuses did not.
- Mapping cannot place a fault in a compile-time constant, a declaration without code, or a comment-only candidate
  set; those locations are `unmapped`, recorded with their reason.
