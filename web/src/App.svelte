<script lang="ts">
  import { onMount } from 'svelte'
  import Library from './Library.svelte'
  import ScoreView from './ScoreView.svelte'
  import { loadPiece, savePiece, openShared, sharedSong, takeInvitation, type Piece } from './lib/library'

  let piece = $state.raw<Piece | null>(null)
  let invited = $state(0) // the list asks for the library again after an invitation
  let opening = $state(sharedSong() !== null) // a song somebody sent
  let trouble = $state('')
  takeInvitation()

  // The open piece is in the address, so that the phone's back button returns to the list.
  async function route() {
    if (takeInvitation()) invited++
    const song = sharedSong()
    if (song) {
      opening = true
      trouble = ''
      let known = ''
      try {
        known = await openShared(song)
      } catch (e) {
        trouble = (e as Error).message
      }
      window.history.replaceState(null, '', known ? `#${known}` : location.pathname + location.search)
      opening = false
    }
    const id = location.hash.slice(1)
    const found = id ? await loadPiece(id) : null
    if (found) trouble = ''
    else if (id) {
      // The address of a piece says where it is in one browser, and nothing to anybody else.
      trouble = 'This song is only on the device it was copied from. Ask the person who sent it to open the song there and tap Share.'
      window.history.replaceState(null, '', location.pathname + location.search)
    }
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

{#if opening}
  <p class="opening" role="status">Opening the song</p>
{:else if piece}
  {#key piece.id}
    <ScoreView saved={piece} close={() => (location.hash = '')} />
  {/key}
{:else}
  {#key invited}
    <Library {trouble} open={(id) => (location.hash = id)} />
  {/key}
{/if}

<style>
  .opening { display: grid; place-content: center; min-height: 100dvh; margin: 0; background: var(--night); color: var(--on-night); font: 500 1.8rem/1.2 var(--serif); }
</style>
