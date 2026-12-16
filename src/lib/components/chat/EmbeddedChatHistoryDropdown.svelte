<script lang="ts">
	import { getContext } from 'svelte';
	import { chatId } from '$lib/stores';

	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import DropdownMenu from '$lib/components/common/DropdownMenu.svelte';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import EditPencilIcon from '$lib/components/layout/Sidebar/icons/EditPencil.svelte';
	import EmbeddedChatHistoryItem from './EmbeddedChatHistoryItem.svelte';

	const i18n = getContext('i18n');

	export let title = '';
	export let chats = [];
	export let canCreateNew = false;
	export let loading = false;

	export let onNewChat: (() => void | Promise<void>) | null = null;
	export let onSelectChat: ((chatId: string) => void | Promise<void>) | null = null;
	export let onDeleteChat: ((chatId: string) => void | Promise<void>) | null = null;

	let show = false;
	let optionsChatId = '';
	let deletingChatId = '';
	let showDeleteConfirm = false;
	let pendingDelete: { id: string; title: string } | null = null;
</script>

<DeleteConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete chat?')}
	on:confirm={async () => {
		const id = pendingDelete?.id;
		if (!id || deletingChatId) return;

		deletingChatId = id;
		try {
			await onDeleteChat?.(id);
		} finally {
			deletingChatId = '';
		}
	}}
>
	<div class=" text-sm text-gray-500 flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class=" font-normal">{pendingDelete?.title}</span>.
	</div>
</DeleteConfirmDialog>

<Dropdown
	bind:show
	align="start"
	sideOffset={6}
	closeOnOutsideClick={optionsChatId === ''}
	onOpenChange={(state) => {
		if (!state) optionsChatId = '';
	}}
>
	<button
		type="button"
		class="group flex min-w-0 items-center gap-1 text-[0.8125rem] font-normal text-gray-600 transition hover:text-gray-900 dark:text-gray-300 dark:hover:text-white"
		aria-label={$i18n.t('Chat history')}
	>
		<span class="min-w-0 truncate">{title}</span>
		<ChevronRight
			className="size-3.5 shrink-0 text-gray-400/70 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 dark:text-gray-500/70"
			strokeWidth="2"
		/>
	</button>

	<div slot="content">
		<DropdownMenu className="min-w-56 max-w-72 max-h-80 overflow-y-auto scrollbar-hidden">
			{#if canCreateNew && !loading}
				<button
					type="button"
					class="text-left"
					on:click={async () => {
						show = false;
						await onNewChat?.();
					}}
				>
					<EditPencilIcon className="size-3.5" strokeWidth="1.5" />
					<span class="min-w-0 truncate">{$i18n.t('New chat')}</span>
				</button>
				<hr class="border-gray-100/70 dark:border-gray-800/60" />
			{/if}

			{#if chats.length > 0}
				{#each chats as item}
					{@const itemTitle =
						item?.id === $chatId ? title : item?.title || item?.chat?.title || $i18n.t('Chat')}
					<EmbeddedChatHistoryItem
						{item}
						title={itemTitle}
						selected={item.id === $chatId}
						deleting={deletingChatId === item.id}
						onSelect={async () => {
							show = false;
							await onSelectChat?.(item.id);
						}}
						onDelete={(id) => {
							if (!id || deletingChatId) return;

							pendingDelete = { id, title: itemTitle };
							optionsChatId = '';
							show = false;
							showDeleteConfirm = true;
						}}
						onMenuOpenChange={(id, state) => {
							optionsChatId = state ? id : '';
						}}
					/>
				{/each}
			{:else}
				<div class="px-2 py-1.5 text-[0.8125rem] text-gray-400 dark:text-gray-500">
					{$i18n.t('No chat history')}
				</div>
			{/if}
		</DropdownMenu>
	</div>
</Dropdown>
