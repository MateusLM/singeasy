<script lang="ts">
  // The four voices, highlighted across one long staff: what the app does, as its picture.
  const LINES = [
    { colour: '#ff86ab', y: [64, 48, 56, 32, 24, 40, 32, 16, 24, 40, 32, 48, 48, 32, 40, 24, 16, 32, 40, 24, 32, 56, 48, 64] },
    { colour: '#ffbf5e', y: [96, 88, 96, 80, 72, 80, 88, 72, 64, 80, 88, 88, 88, 88, 80, 64, 72, 88, 80, 72, 80, 96, 88, 96] },
    { colour: '#52d6b5', y: [136, 128, 112, 120, 128, 112, 120, 128, 112, 104, 120, 128, 128, 120, 104, 112, 128, 120, 112, 128, 120, 112, 128, 136] },
    { colour: '#8ea6ff', y: [184, 168, 176, 160, 152, 168, 176, 160, 168, 152, 176, 184, 184, 176, 152, 168, 160, 176, 168, 152, 160, 176, 168, 184] },
  ]
  const x = (i: number) => 30 + i * 67
</script>

<svg viewBox="0 0 1600 210" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
  {#each [32, 48, 64, 80, 96, 128, 144, 160, 176, 192] as y}<path class="staff" d="M0 {y}H1600" />{/each}
  {#each LINES as l, k}
    <path class="line" pathLength="1" style:animation-delay="{k * 130}ms" stroke={l.colour} d={'M' + l.y.map((y, i) => `${x(i)} ${y}`).join('L')} />
    {#each l.y as y, i}<ellipse cx={x(i)} cy={y} rx="8" ry="6" transform="rotate(-20 {x(i)} {y})" />{/each}
  {/each}
</svg>

<style>
  svg { display: block; width: 100%; height: 100%; }
  .staff { stroke: #fff; stroke-opacity: 0.16; stroke-width: 1; }
  .line { fill: none; stroke-width: 19; stroke-linecap: round; stroke-linejoin: round; opacity: 0.62; stroke-dasharray: 1; animation: draw 1.3s var(--ease) backwards; }
  ellipse { fill: #fff; }
  @keyframes draw { from { stroke-dashoffset: 1; } to { stroke-dashoffset: 0; } }
</style>
