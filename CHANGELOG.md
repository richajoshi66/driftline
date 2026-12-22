# Changelog

Notable changes to Driftline. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Added

- Repository scaffold.
- API foundation: validated settings, one error envelope with correlation ids, JSON logs, a health endpoint.
- Architecture rules checked from source, each with a canary that must keep failing, and a pull-request gate (lint, format, strict types, architecture, tests with a 90% branch-coverage floor, dependency audit, secret scan).
- Design document and the first decision record.
