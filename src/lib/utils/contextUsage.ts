import { getUsageTokenCount } from '$lib/utils';

type ContextMessage = {
	id?: string;
	content?: unknown;
	output?: unknown[];
	tool_calls?: unknown;
	files?: unknown[];
	usage?: Record<string, unknown>;
	info?: { usage?: Record<string, unknown> };
	meta?: { context_compacted_usage_ids?: unknown } | null;
	contextSummary?: string | null;
	context_summary?: string | null;
};

export const estimateTokens = (value: unknown): number => {
	if (value === null || value === undefined || value === '') return 0;
	if (typeof value !== 'string') {
		try {
			value = JSON.stringify(value);
		} catch {
			value = String(value);
		}
	}
	return Math.max(1, Math.floor(String(value).length / 4));
};

export const estimateMessagesTokens = (messages: ContextMessage[]): number =>
	messages.reduce((total, message) => {
		// Structured output already includes the assistant text and tool calls.
		let next = total + 4;
		next += message.output?.length
			? estimateTokens(message.output)
			: estimateTokens(message.content) + estimateTokens(message.tool_calls);
		if (message.files?.length) {
			next += estimateTokens(
				JSON.stringify(message.files).replace(/data:[\w/+.;=%-]*;base64,[A-Za-z0-9+/=]*/g, '')
			);
		}
		return next;
	}, 0);

// Usage objects survive message copies between streaming events. Weak keys let old
// checkpoints disappear when a new usage snapshot or chat replaces them.
const usageCheckpoints = new WeakMap<object, number>();

export const captureUsageCheckpoint = (message: ContextMessage): void => {
	const usage = message.usage ?? message.info?.usage;
	// Tool results that end the reply came back after the report.
	const output = [...((message.output ?? []) as { type?: string }[])];
	while (output.at(-1)?.type === 'function_call_output') output.pop();
	if (usage) usageCheckpoints.set(usage, estimateMessagesTokens([{ ...message, output }]));
};

export const estimateUsageGrowth = (message: ContextMessage): number => {
	const usage = message.usage ?? message.info?.usage;
	if (!usage) return 0;
	const tokens = estimateMessagesTokens([message]);
	if (!usageCheckpoints.has(usage)) {
		// shortcut: loaded chats anchor here; persist checkpoints if reloads must retain in-flight estimates.
		captureUsageCheckpoint(message);
	}
	return Math.max(0, tokens - usageCheckpoints.get(usage)!);
};

const getContextSummary = (message: ContextMessage): string | null => {
	const value = message.contextSummary ?? message.context_summary;
	return typeof value === 'string' && value.trim() ? value : null;
};

// Automatic compaction keeps old messages around for display, but the usage they
// reported was measured before the history was replaced. The checkpoint lists them.
const getCompactedUsageIds = (message: ContextMessage): Set<string> => {
	const ids = new Set<string>();
	const value = message.meta?.context_compacted_usage_ids;
	if (Array.isArray(value)) {
		for (const id of value) {
			if (typeof id === 'string') ids.add(id);
		}
	}
	return ids;
};

export const estimateRequestTokens = (messages: ContextMessage[], system: string): number => {
	let summary = '';
	let startIdx = 0;
	let hasSummary = false;
	for (let idx = 0; idx < messages.length; idx += 1) {
		const value = getContextSummary(messages[idx]);
		if (value) {
			summary = value;
			startIdx = idx;
			hasSummary = true;
		}
	}

	const activeMessages = messages.slice(startIdx);
	const compactedUsageIds =
		hasSummary && activeMessages.length
			? getCompactedUsageIds(activeMessages[0])
			: new Set<string>();

	for (let idx = activeMessages.length - 1; idx >= 0; idx -= 1) {
		const message = activeMessages[idx];
		// The checkpoint's own usage and the usage it marks describe the replaced history.
		if ((hasSummary && idx === 0) || (message.id && compactedUsageIds.has(message.id))) continue;
		const usageTokens = getUsageTokenCount(message.usage ?? message.info?.usage);
		if (usageTokens) {
			return (
				usageTokens +
				estimateUsageGrowth(message) +
				estimateMessagesTokens(activeMessages.slice(idx + 1))
			);
		}
	}
	return estimateTokens(system) + estimateTokens(summary) + estimateMessagesTokens(activeMessages);
};
