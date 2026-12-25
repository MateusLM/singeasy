<script lang="ts">
  // A small picture of a piece: how its own tune begins, highlighted on a staff.
  let { tune, colour }: { tune: number[]; colour: string } = $props()
  const points = $derived.by(() => {
    const [low, high] = [Math.min(...tune), Math.max(...tune)]
    const step = tune.length > 1 ? 76 / (tune.length - 1) : 0
    return tune.map((m, i) => ({ x: 12 + i * step, y: high === low ? 32 : 48 - ((m - low) / (high - low)) * 32 }))
  })
</script>

<svg viewBox="0 0 100 64" aria-hidden="true">
  {#each [16, 24, 32, 40, 48] as y}<path class="staff" d="M0 {y}H100" />{/each}
  {#if points.length > 1}<path class="line" d={'M' + points.map((p) => `${p.x} ${p.y}`).join('L')} stroke={colour} />{/if}
  {#each points as p}<ellipse cx={p.x} cy={p.y} rx="3.6" ry="2.7" transform="rotate(-20 {p.x} {p.y})" />{/each}
</svg>

<style>
  svg { display: block; width: 100%; height: 100%; }
  .staff { stroke: var(--ink); stroke-opacity: 0.28; stroke-width: 0.8; }
  .line { fill: none; stroke-width: 11; stroke-linecap: round; stroke-linejoin: round; opacity: 0.5; }
  ellipse { fill: var(--ink); }
</style>
