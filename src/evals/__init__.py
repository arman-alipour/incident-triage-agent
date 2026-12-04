"""Eval harness: injects faults, runs every setup against the same fault window, grades results.

Kept in its own package on purpose. Nothing under src/triage imports from here, and a test
enforces it, so the agent can't reach the answer key.
"""
