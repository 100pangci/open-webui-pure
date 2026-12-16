import { describe, expect, it } from 'vitest';
import {
	captureUsageCheckpoint,
	estimateMessagesTokens,
	estimateRequestTokens,
	estimateTokens,
	estimateUsageGrowth
} from './contextUsage';

describe('estimateTokens', () => {
	it.each([null, undefined, ''])('returns zero for empty values: %s', (value) => {
		expect(estimateTokens(value)).toBe(0);
	});

	it('estimates four characters per token with a floor of one', () => {
		expect(estimateTokens('a')).toBe(1);
		expect(estimateTokens('abcd')).toBe(1);
		expect(estimateTokens('a'.repeat(400))).toBe(100);
	});

	it('serializes values before estimating', () => {
		expect(estimateTokens({ key: 'value' })).toBe(estimateTokens(JSON.stringify({ key: 'value' })));
	});
});

describe('estimateMessagesTokens', () => {
	it('counts message overhead and content', () => {
		expect(estimateMessagesTokens([{ content: 'a'.repeat(400) }])).toBe(104);
	});

	it('uses structured output instead of content and tool calls', () => {
		const output = [{ type: 'message', content: [{ type: 'output_text', text: 'a'.repeat(400) }] }];
		const message = { content: 'a'.repeat(40_000), tool_calls: 'a'.repeat(40_000), output };

		expect(estimateMessagesTokens([message])).toBe(4 + estimateTokens(output));
	});

	it('does not count base64 image payloads', () => {
		const message = {
			content: 'hi',
			files: [
				{ type: 'image', url: `data:image/png;base64,${'A'.repeat(100_000)}` },
				{ type: 'file', url: '/api/v1/files/file-id/content' }
			]
		};

		expect(estimateMessagesTokens([message])).toBeLessThan(50);
	});
});

describe('estimateUsageGrowth', () => {
	it('returns zero without a usage checkpoint', () => {
		expect(estimateUsageGrowth({ content: 'a'.repeat(400) })).toBe(0);
	});

	it('returns growth since the captured checkpoint', () => {
		const usage = {};
		const message = { content: 'a'.repeat(400), usage };

		captureUsageCheckpoint(message);
		expect(estimateUsageGrowth(message)).toBe(0);

		message.content += 'b'.repeat(400);
		expect(estimateUsageGrowth(message)).toBe(100);
	});

	it('anchors loaded chats on first use and reports no growth', () => {
		const usage = {};
		const message = { content: 'a'.repeat(400), usage };

		expect(estimateUsageGrowth(message)).toBe(0);

		message.content += 'b'.repeat(400);
		expect(estimateUsageGrowth(message)).toBe(100);
	});
});

describe('estimateRequestTokens', () => {
	it('uses the latest usage plus trailing messages', () => {
		const usage = { prompt_tokens: 100 };
		const last = { id: 'assistant', content: 'a'.repeat(400), usage };
		captureUsageCheckpoint(last);

		last.content += 'b'.repeat(400);

		const messages = [last, { id: 'next', content: 'a'.repeat(400) }];

		expect(estimateRequestTokens(messages, 'a'.repeat(40))).toBe(100 + 100 + 104);
	});

	it('counts only the summary and the messages after it', () => {
		const system = 'a'.repeat(40);
		const summary = 's'.repeat(400);
		const messages = [
			{ id: 'old', content: 'a'.repeat(4000) },
			{ id: 'summary', content: '', contextSummary: summary },
			{ id: 'next', content: 'a'.repeat(400) }
		];

		expect(estimateRequestTokens(messages, system)).toBe(
			estimateTokens(system) +
				estimateTokens(summary) +
				estimateMessagesTokens([messages[1], messages[2]])
		);
	});

	it('ignores the summary checkpoint usage', () => {
		const system = 'a'.repeat(40);
		const summary = 's'.repeat(400);
		const messages = [
			{
				id: 'summary',
				content: '',
				contextSummary: summary,
				usage: { prompt_tokens: 50_000 }
			},
			{ id: 'next', content: 'a'.repeat(400) }
		];

		expect(estimateRequestTokens(messages, system)).toBe(
			estimateTokens(system) +
				estimateTokens(summary) +
				estimateMessagesTokens([messages[0], messages[1]])
		);
	});

	it('ignores usage of retained messages listed by the compaction checkpoint', () => {
		const messages = [
			{
				id: 'summary',
				content: '',
				contextSummary: 's'.repeat(400),
				meta: { context_compacted_usage_ids: ['stale'] }
			},
			{ id: 'fresh', content: 'a'.repeat(400), usage: { prompt_tokens: 200 } },
			{ id: 'stale', content: 'b'.repeat(400), usage: { prompt_tokens: 9000 } }
		];

		expect(estimateRequestTokens(messages, 'a'.repeat(40))).toBe(200 + 104);
	});
});
