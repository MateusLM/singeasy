<script lang="ts">
  import { onMount } from 'svelte'
  import Library from './Library.svelte'
  import ScoreView from './ScoreView.svelte'
  import { loadPiece, savePiece, type Piece } from './lib/library'

  let piece = $state.raw<Piece | null>(null)

  // The open piece is in the address, so that the phone's back button returns to the list.
  async function route() {
    const id = location.hash.slice(1)
    const found = id ? await loadPiece(id) : null
    if (found) {
      found.opened = Date.now()
      await savePiece(found)
    }
    piece = found ?? null
  }
  onMount(route)
  localStorage.removeItem('singeasy-reader') // earlier versions kept an address and a key there
</script>

<svelte:window onhashchange={route} />

{#if piece}
  {#key piece.id}
    <ScoreView saved={piece} close={() => (location.hash = '')} />
  {/key}
{:else}
  <Library open={(id) => (location.hash = id)} />
{/if}
