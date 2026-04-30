# Session worker

Python Temporal worker for durable Dari sessions.

The worker owns orchestration in `app/workflow/session_workflow.py` and runs sandbox-backed activities for upstream Pi steppable RPC, provider calls, and tool execution. Pi snapshots are treated as opaque upstream data and persisted through the snapshot store; the sandbox Pi process is disposable.
