# Changelog

## [2.0.1] - 2026-12-05

Recompile when a selected test class has no class file after the metadata export (Mockito 12-38 lost all
compiled tests, so their datasets had no tests); fail the bug if a class is still missing.

## [2.0.0] - 2026-12-04

Rewrite for correct fault-localization inputs; output is efl-dataset-v3 only. See README.md, section "Changes".
