export function applySessionOps(runtime: any, ops: any[] | undefined) {
	for (const op of ops ?? []) {
		if (op?.type === "append_message") {
			runtime.session.sessionManager.appendMessage(op.message);
		} else if (op?.type === "append_custom_message") {
			runtime.session.sessionManager.appendCustomMessageEntry(
				op.customType,
				op.content,
				op.display,
				op.details,
			);
		} else if (op?.type === "append_compaction") {
			runtime.session.sessionManager.appendCompaction(
				op.summary,
				op.firstKeptEntryId,
				op.tokensBefore,
				op.details,
				op.fromExtension,
			);
		}
	}
}
