# Approval step

A minimal example for Forge's explicit stepping API.

The agent asks Pi for the next model request with `session.step()`, lets trusted application code inspect or replace the model response, then resumes with `session.advance()`.

Use this shape when your product needs human approval, deterministic policy checks, or custom model routing between agent turns.
