<script lang="ts">
  import type { DetourFilter, SortOption, ViewMode } from '../types';

  let {
    shownCount,
    totalCount,
    searchQuery,
    currentFilter,
    sortOption,
    viewMode,
    onResetFilters,
    onSortChange,
    onViewModeChange
  }: {
    shownCount: number;
    totalCount: number;
    searchQuery: string;
    currentFilter: DetourFilter;
    sortOption: SortOption;
    viewMode: ViewMode;
    onResetFilters: () => void;
    onSortChange: (sort: SortOption) => void;
    onViewModeChange: (mode: ViewMode) => void;
  } = $props();
</script>

<div class="mb-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 bg-surface p-2.5 rounded-xl border border-line">
  <div class="flex items-center gap-2 text-xs font-mono text-muted">
    <span>
      Showing <strong class="text-heading">{shownCount}</strong> of
      <strong class="text-heading">{totalCount}</strong> packages
    </span>
    {#if searchQuery || currentFilter !== 'all'}
      <button
        type="button"
        onclick={onResetFilters}
        class="text-[11px] text-accent-soft-fg hover:underline cursor-pointer ml-1"
      >
        Reset filters
      </button>
    {/if}
  </div>

  <div class="flex items-center gap-3 self-end sm:self-auto">
    <div class="flex items-center gap-1.5 text-xs text-muted font-mono">
      <label for="sort-select">Sort:</label>
      <select
        id="sort-select"
        value={sortOption}
        onchange={(e) => onSortChange((e.target as HTMLSelectElement).value as SortOption)}
        class="bg-bg border border-line rounded-lg px-2.5 py-1 text-xs font-mono text-heading focus:outline-none focus:border-accent cursor-pointer"
      >
        <option value="age-desc">Age: Oldest first</option>
        <option value="age-asc">Age: Newest first</option>
        <option value="name-asc">Name: A to Z</option>
        <option value="name-desc">Name: Z to A</option>
        <option value="ready">Ready to release</option>
        <option value="kind">Kind (Hold/Fix/PR)</option>
      </select>
    </div>

    <div class="flex items-center bg-bg border border-line rounded-xl p-0.5" role="group" aria-label="View mode">
      <button
        type="button"
        aria-pressed={viewMode === 'grid'}
        onclick={() => onViewModeChange('grid')}
        class="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-mono transition cursor-pointer {viewMode === 'grid'
          ? 'bg-accent text-accent-fg font-semibold shadow-xs'
          : 'text-muted hover:text-heading'}"
        title="Grid view"
      >
        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2V6zM14 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2V6zM4 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2v-2zM14 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2v-2z" />
        </svg>
        <span>Grid</span>
      </button>

      <button
        type="button"
        aria-pressed={viewMode === 'list'}
        onclick={() => onViewModeChange('list')}
        class="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-mono transition cursor-pointer {viewMode === 'list'
          ? 'bg-accent text-accent-fg font-semibold shadow-xs'
          : 'text-muted hover:text-heading'}"
        title="List view (dense)"
      >
        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h16" />
        </svg>
        <span>List</span>
      </button>
    </div>
  </div>
</div>
