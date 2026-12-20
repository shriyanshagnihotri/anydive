# Bench

> **Pending.** The bench harness has not merged yet, and no results have been produced.

<!-- TODO(A-11): fill from A-9 (bench/) once merged; publish only numbers the bench has produced. -->

The bench will run a fixed suite of tasks against each configured model and report speed, success and
cost per model, using the metric names in contract C-11 (burst gap, actions per burst, time to first
action, task success, repeat success over ten runs, tokens and cost).

Tasks run against synthetic fixtures in `bench/fixtures/`, never against real accounts or sites.

This page will cover running the suite, reading a report, and adding a task. Until the bench has produced
results, AnyDive makes no claims about speed or success compared with anything else.
